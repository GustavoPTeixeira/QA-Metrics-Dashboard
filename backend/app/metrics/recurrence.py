"""
Novo vs recorrente (V1, etapa 2): o que apareceu, o que voltou e em que parte do sistema.

Regras combinadas (docs/BACKLOG.md, seção 0.1):
- Reaberto: voltou de Resolved/Closed para Open/In Progress. Conta na data da reabertura.
- Repetido: o time marcou como repetição de um problema anterior, com a label ou com um link
  de duplicata. Conta na data de criação do ticket novo.
- Recorrente = reaberto ou repetido. Novo = criado no período e não recorrente.
- Duplicata de um bug que ainda estava aberto quando a cópia foi criada é o mesmo problema
  reportado duas vezes: nem novo nem recorrente, contada à parte. Com a label, é sempre repetido.
- Cada ticket conta uma vez no total do período; a tendência aplica a mesma regra a cada semana.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Query, Session

from app.db.models import Connection, Issue, IssueTransition, Module
from app.domain.enums import IssueStatus, IssueType, Provider

UNRESOLVED = (IssueStatus.OPEN, IssueStatus.IN_PROGRESS)
DONE = (IssueStatus.RESOLVED, IssueStatus.CLOSED)


@dataclass(frozen=True)
class Period:
    """Dias de `first` a `last`, os dois incluídos, em UTC."""

    first: date
    last: date

    @property
    def start(self) -> datetime:
        return datetime.combine(self.first, time.min, tzinfo=timezone.utc)

    @property
    def end(self) -> datetime:
        # Exclusivo: meia-noite do dia seguinte ao último
        return datetime.combine(self.last + timedelta(days=1), time.min, tzinfo=timezone.utc)


@dataclass(frozen=True)
class RecurrenceFilters:
    """Recorte da tela: tipo do ticket (None = todos), conexões e parte do sistema."""

    issue_type: str | None = "Bug"
    connection_ids: tuple[str, ...] = ()
    module_id: str | None = None


@dataclass(frozen=True)
class RepeatMark:
    """Ligação do ticket com um problema anterior."""

    # "repeated" ou "duplicate" (cópia de um bug que ainda estava aberto)
    kind: str
    original_key: str | None = None
    original_url: str | None = None


@dataclass
class TicketInPeriod:
    issue: Issue
    created_in_period: bool
    # Reaberturas dentro do período, em ordem
    reopened_at: list[datetime] = field(default_factory=list)
    # Só nos tickets criados no período: a repetição conta na data de criação
    mark: RepeatMark | None = None

    @property
    def repeated(self) -> bool:
        return self.mark is not None and self.mark.kind == "repeated"

    @property
    def kind(self) -> str:
        """Classe do ticket no período: recurring, duplicate ou new."""
        if self.reopened_at or self.repeated:
            return "recurring"
        return "duplicate" if self.mark is not None else "new"


def as_utc(value: datetime) -> datetime:
    # SQLite devolve datetimes sem fuso; tudo é gravado em UTC
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _filtered(query: Query, filters: RecurrenceFilters) -> Query:
    """Tickets que entram nas contas: ainda existem na ferramenta e estão no recorte."""
    # Épico não conta como ticket (D10): ele só agrupa, e os tickets dele contam no épico
    query = query.filter(Issue.removed_at_source_at.is_(None), Issue.issue_type != IssueType.EPIC.value)
    if filters.issue_type:
        query = query.filter(Issue.issue_type == filters.issue_type)
    if filters.connection_ids:
        query = query.filter(Issue.connection_id.in_(filters.connection_ids))
    if filters.module_id:
        query = query.filter(Issue.module_id == filters.module_id)
    return query


def tickets_in_period(session: Session, period: Period, filters: RecurrenceFilters) -> list[TicketInPeriod]:
    """Tickets criados ou reabertos no período, com as reaberturas e a marca de repetição."""
    start, end = period.start, period.end
    found: dict[str, TicketInPeriod] = {}
    created = _filtered(session.query(Issue), filters).filter(Issue.created_at >= start, Issue.created_at < end)
    for issue in created:
        found[issue.id] = TicketInPeriod(issue, created_in_period=True)

    reopens = (
        _filtered(session.query(Issue, IssueTransition.transitioned_at), filters)
        .join(IssueTransition, IssueTransition.issue_id == Issue.id)
        .filter(
            IssueTransition.from_status.in_(DONE),
            IssueTransition.to_status.in_(UNRESOLVED),
            IssueTransition.transitioned_at >= start,
            IssueTransition.transitioned_at < end,
        )
        .order_by(IssueTransition.transitioned_at)
    )
    for issue, reopened_at in reopens:
        ticket = found.setdefault(issue.id, TicketInPeriod(issue, created_in_period=False))
        ticket.reopened_at.append(as_utc(reopened_at))

    marks = _repeat_marks(session, [t.issue for t in found.values() if t.created_in_period])
    for ticket in found.values():
        ticket.mark = marks.get(ticket.issue.id)
    return list(found.values())


def _repeat_marks(session: Session, issues: list[Issue]) -> dict[str, RepeatMark]:
    """Marca de cada ticket: repetido (label ou link para um original) ou duplicata de um bug aberto."""
    keys = {link["key"] for issue in issues for link in issue.duplicate_links or []}
    # O original pode ser de outro tipo ou de outra parte do sistema: os filtros não valem aqui
    others = {o.external_key: o for o in session.query(Issue).filter(Issue.external_key.in_(keys))} if keys else {}
    history = _history(session, [o.id for o in others.values()])

    marks: dict[str, RepeatMark] = {}
    for issue in issues:
        mark = None
        for link in issue.duplicate_links or []:
            other = others.get(link["key"])
            if not _is_copy(issue, other, link):
                continue
            url = other.source_url if other is not None else None
            if other is not None and _status_at(other, history, as_utc(issue.created_at)) in UNRESOLVED:
                # O original ainda estava aberto: o mesmo problema reportado duas vezes
                mark = mark or RepeatMark("duplicate", link["key"], url)
            else:
                mark = RepeatMark("repeated", link["key"], url)
                break
        if issue.recurring_label:
            # Com a label, o time já disse que é repetição, mesmo de um bug ainda aberto
            mark = RepeatMark("repeated", mark.original_key if mark else None, mark.original_url if mark else None)
        if mark is not None:
            marks[issue.id] = mark
    return marks


def _is_copy(issue: Issue, other: Issue | None, link: dict) -> bool:
    """O ticket é a cópia? Com os dois no dashboard, o mais novo é; sem o outro, vale o sentido do link."""
    if other is not None:
        mine, theirs = as_utc(issue.created_at), as_utc(other.created_at)
        if mine != theirs:
            return mine > theirs
    return bool(link.get("is_copy"))


def _history(session: Session, issue_ids: list[str]) -> dict[str, list[IssueTransition]]:
    by_issue: dict[str, list[IssueTransition]] = defaultdict(list)
    if issue_ids:
        rows = (
            session.query(IssueTransition)
            .filter(IssueTransition.issue_id.in_(issue_ids))
            .order_by(IssueTransition.transitioned_at)
        )
        for transition in rows:
            by_issue[transition.issue_id].append(transition)
    return by_issue


def _status_at(issue: Issue, history: dict[str, list[IssueTransition]], when: datetime) -> IssueStatus:
    """Status do ticket num instante, pelo histórico gravado (antes da primeira transição, aberto)."""
    status = IssueStatus.OPEN
    for transition in history.get(issue.id, []):
        if as_utc(transition.transitioned_at) > when:
            break
        status = transition.to_status
    return status


def recurrence_summary(session: Session, period: Period, filters: RecurrenceFilters) -> dict[str, Any]:
    """Contagens do período, tendência semanal e partes do sistema com mais problemas."""
    tickets = tickets_in_period(session, period, filters)
    open_now = _filtered(session.query(Issue), filters).filter(Issue.status.in_(UNRESOLVED)).count()
    return {
        "totals": {
            "new": sum(t.kind == "new" for t in tickets),
            "recurring": sum(t.kind == "recurring" for t in tickets),
            # Um ticket pode ser reaberto e repetido: os dois juntos podem passar de "recurring"
            "reopened": sum(bool(t.reopened_at) for t in tickets),
            "repeated": sum(t.repeated for t in tickets),
            "duplicate_reports": sum(t.kind == "duplicate" for t in tickets),
            # Abertos agora, qualquer que seja o período
            "open": open_now,
        },
        "weeks": _weeks(tickets, period),
        "modules": _modules(session, tickets, filters),
    }


def _weeks(tickets: list[TicketInPeriod], period: Period) -> list[dict[str, Any]]:
    """A mesma regra semana a semana (segunda a domingo, UTC), só com os dias do período."""
    weeks = []
    monday = period.first - timedelta(days=period.first.weekday())
    while monday <= period.last:
        week = Period(max(monday, period.first), min(monday + timedelta(days=6), period.last))
        new = recurring = 0
        for ticket in tickets:
            created = ticket.created_in_period and week.start <= as_utc(ticket.issue.created_at) < week.end
            if any(week.start <= at < week.end for at in ticket.reopened_at) or (created and ticket.repeated):
                recurring += 1
            elif created and ticket.mark is None:
                new += 1
        weeks.append({"start": monday.isoformat(), "new": new, "recurring": recurring})
        monday += timedelta(days=7)
    return weeks


def _modules(session: Session, tickets: list[TicketInPeriod], filters: RecurrenceFilters) -> list[dict[str, Any]]:
    """Partes do sistema com novos ou recorrentes no período, as com mais problemas primeiro."""
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"new": 0, "recurring": 0})
    for ticket in tickets:
        if ticket.kind in ("new", "recurring"):
            counts[ticket.issue.module_id][ticket.kind] += 1
    if not counts:
        return []
    open_by_module = dict(
        _filtered(session.query(Issue.module_id, func.count(Issue.id)), filters)
        .filter(Issue.status.in_(UNRESOLVED), Issue.module_id.in_(list(counts)))
        .group_by(Issue.module_id)
        .all()
    )
    modules = session.query(Module).filter(Module.id.in_(list(counts))).all()
    connection_ids = {m.connection_id for m in modules if m.connection_id}
    teams = {c.id: c.name for c in session.query(Connection).filter(Connection.id.in_(connection_ids))}
    rows = [
        {
            "id": module.id,
            "name": module.name,
            "url": module.source_url,
            # Time dono: o nome da conexão; sem conexão (ingestão manual), o time gravado na parte do sistema
            "team": teams.get(module.connection_id) or module.owner_team,
            **counts[module.id],
            "open": open_by_module.get(module.id, 0),
        }
        for module in modules
    ]
    rows.sort(key=lambda r: (-(r["new"] + r["recurring"]), -r["recurring"], r["name"].lower()))
    return rows


def recurrence_tickets(
    session: Session, period: Period, filters: RecurrenceFilters, kind: str, limit: int, offset: int
) -> dict[str, Any]:
    """Lista de novos, recorrentes ou duplicatas do período, os mais recentes primeiro."""
    tickets = [t for t in tickets_in_period(session, period, filters) if t.kind == kind]
    tickets.sort(key=lambda t: (_last_event(t), t.issue.external_key), reverse=True)
    page = tickets[offset:offset + limit]
    modules = {m.id: m for m in session.query(Module).filter(Module.id.in_({t.issue.module_id for t in page}))}
    connection_ids = {t.issue.connection_id for t in page if t.issue.connection_id}
    connections = {c.id: c.name for c in session.query(Connection).filter(Connection.id.in_(connection_ids))}
    return {"total": len(tickets), "items": [_ticket_row(t, modules, connections) for t in page]}


def _last_event(ticket: TicketInPeriod) -> datetime:
    """Quando o ticket apareceu ou voltou dentro do período."""
    events = list(ticket.reopened_at)
    if ticket.created_in_period:
        events.append(as_utc(ticket.issue.created_at))
    return max(events)


def _ticket_row(ticket: TicketInPeriod, modules: dict[str, Module], connections: dict[str, str]) -> dict[str, Any]:
    issue, mark = ticket.issue, ticket.mark
    module = modules.get(issue.module_id)
    try:
        provider = Provider(issue.provider).display_name
    except ValueError:
        provider = issue.provider
    return {
        "id": issue.id,
        "key": issue.external_key,
        "title": issue.title,
        "url": issue.source_url,
        "kind": ticket.kind,
        "reasons": (["reopened"] if ticket.reopened_at else []) + (["repeated"] if ticket.repeated else []),
        "reopen_count": len(ticket.reopened_at),
        "last_reopened_at": ticket.reopened_at[-1].isoformat() if ticket.reopened_at else None,
        # Repetido: o problema anterior; duplicata: o bug ainda aberto que ela copia
        "original": {"key": mark.original_key, "url": mark.original_url} if mark and mark.original_key else None,
        "label": issue.recurring_label,
        "status": issue.status.value,
        "raw_status": issue.raw_status,
        "severity": issue.severity.value,
        "issue_type": issue.issue_type,
        "created_at": as_utc(issue.created_at).isoformat(),
        "module": {"id": module.id, "name": module.name, "url": module.source_url} if module else None,
        "connection": connections.get(issue.connection_id) if issue.connection_id else None,
        "provider": provider,
    }
