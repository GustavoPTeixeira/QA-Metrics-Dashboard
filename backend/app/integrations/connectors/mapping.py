"""
Mapping: como os dados de uma ferramenta viram o modelo canônico.

Cada conector traz um mapping padrão; o time pode sobrescrever qualquer parte
(ex.: dizer que a lista "Pronto p/ QA" do Trello é Resolved).

Comparação de textos: tudo é normalizado (minúsculas, pontuação vira espaço) e a
chave casa por palavra/frase inteira — "high" casa "severity: high", mas não
"highlight"; "prod" casa "env:prod", mas não "product-catalog".
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, field_validator

from app.domain.enums import FoundIn, IssueStatus, IssueType, Severity
from app.domain.schemas import DuplicateLink, IssueIngestPayload, StatusEntry
from app.integrations.connectors.base import RawTicket


def norm(value: str) -> str:
    return re.sub(r"[\W_]+", " ", value.lower()).strip()


def phrase_match(key: str, value: str) -> bool:
    k = norm(key)
    return bool(k) and f" {k} " in f" {norm(value)} "

def _check_source(value: str, allow_epic: bool = False) -> str:
    """Origem de um dado no mapping: "labels", "field:<nome>" e, só na parte do sistema, "epic"."""
    if allow_epic and value == "epic":
        return value
    if value != "labels" and not (value.startswith("field:") and len(value) > len("field:")):
        options = '"epic", "labels"' if allow_epic else '"labels"'
        raise ValueError(f'must be {options} or "field:<name>"')
    return value

class ConnectorMapping(BaseModel):
    # Status: nome do status/lista -> status canônico; depois a categoria da ferramenta
    status_map: dict[str, IssueStatus] = {}
    status_category_map: dict[str, IssueStatus] = {}
    # Labels que movem um ticket Open para outro status (ferramentas sem "em andamento" nativo)
    status_label_map: dict[str, IssueStatus] = {}
    default_status: IssueStatus = IssueStatus.OPEN

    # Severidade: de onde ler ("labels" ou "field:<nome>") e como traduzir; a ordem define prioridade
    severity_source: str = "labels"
    severity_map: dict[str, Severity] = {}
    default_severity: Severity = Severity.MEDIUM

    # Tipo: tipo nativo da ferramenta; sem ele, labels de bug ou sinais (severidade/produção)
    type_map: dict[str, IssueType] = {}
    bug_labels: list[str] = []
    infer_bug_from_signals: bool = False
    default_type: IssueType = IssueType.BUG

    # Ambiente onde foi encontrado
    found_in_source: str = "labels"
    prod_values: list[str] = ["prod", "production", "escaped"]

    # Parte do sistema: o épico ("epic"), uma label com prefixo (ex.: "epic:Checkout") ou um campo
    module_source: str = "labels"
    module_label_prefix: str = "epic:"
    # Tickets sem parte do sistema ficam neste grupo, visível na tela
    default_module: str = "No epic"

    # Repetido (V1, etapa 2): labels que marcam um ticket como repetição de um problema anterior
    # e tipos de link de duplicata (Jira, Azure DevOps)
    recurring_labels: list[str] = ["recurring"]
    duplicate_link_types: list[str] = ["Duplicate"]

    @field_validator("status_map", "status_category_map", "status_label_map", "severity_map", "type_map")
    @classmethod
    def _normalize_keys(cls, value: dict[str, Any]) -> dict[str, Any]:
        # A ordem de inserção é mantida; chave repetida após normalizar fica com o último valor
        return {norm(k): v for k, v in value.items() if norm(k)}

    @field_validator("severity_source", "found_in_source")
    @classmethod
    def _validate_source(cls, value: str) -> str:
        return _check_source(value)

    @field_validator("module_source")
    @classmethod
    def _validate_module_source(cls, value: str) -> str:
        return _check_source(value, allow_epic=True)

    def merged(self, override: dict[str, Any] | None) -> ConnectorMapping:
        """Aplica o override do time: dicionários são mesclados, o resto é substituído."""
        if not override:
            return self
        data = self.model_dump()
        for key, value in override.items():
            if key not in data:
                raise ValueError(f"Unknown mapping field: {key}")
            if isinstance(data[key], dict) and isinstance(value, dict):
                data[key] = {**data[key], **value}
            else:
                data[key] = value
        return ConnectorMapping.model_validate(data)

    def lookup_status(self, raw_status: str | None, category: str | None = None) -> IssueStatus | None:
        """Status mapeado explicitamente, ou None se cair no default."""
        key = norm(raw_status or "")
        if key and key in self.status_map:
            return self.status_map[key]
        cat = norm(category or "")
        if cat and cat in self.status_category_map:
            return self.status_category_map[cat]
        return None

    def referenced_fields(self) -> set[str]:
        return {
            source.removeprefix("field:")
            for source in (self.severity_source, self.found_in_source, self.module_source)
            if source.startswith("field:")
        }


def _source_values(raw: RawTicket, source: str) -> list[str]:
    if source == "labels":
        return raw.labels
    value = raw.fields.get(source.removeprefix("field:"))
    return [value] if value else []


def resolve_status(raw: RawTicket, mapping: ConnectorMapping) -> tuple[IssueStatus, str]:
    """Status canônico e de onde ele veio: "status", "label" ou "default"."""
    status = mapping.lookup_status(raw.raw_status, raw.status_category)
    origin = "status"
    if status is None:
        status, origin = mapping.default_status, "default"
    if status == IssueStatus.OPEN:
        for key, mapped in mapping.status_label_map.items():
            if any(phrase_match(key, label) for label in raw.labels):
                return mapped, "label"
    return status, origin


def resolve_severity(raw: RawTicket, mapping: ConnectorMapping) -> Severity | None:
    values = _source_values(raw, mapping.severity_source)
    for key, severity in mapping.severity_map.items():
        if any(phrase_match(key, v) for v in values):
            return severity
    return None


def resolve_module(raw: RawTicket, mapping: ConnectorMapping) -> tuple[str | None, str | None, str | None]:
    """Parte do sistema do ticket: (nome, chave do épico, link). Nome None = não encontrada."""
    if mapping.module_source == "epic":
        if raw.epic is None:
            return None, None, None
        return raw.epic.name.strip() or raw.epic.key, raw.epic.key, raw.epic.url
    if mapping.module_source == "labels":
        prefix = mapping.module_label_prefix.lower()
        for label in raw.labels:
            if prefix and label.lower().startswith(prefix):
                return label[len(prefix):].strip() or None, None, None
        return None, None, None
    value = (raw.fields.get(mapping.module_source.removeprefix("field:")) or "").strip()
    return value or None, None, None


def resolve_recurrence(
    raw: RawTicket, mapping: ConnectorMapping
) -> tuple[str | None, list[DuplicateLink] | None]:
    """Marcas de repetição do ticket: a label do time (se houver) e os links de duplicata."""
    label = next(
        (lbl for lbl in raw.labels if any(phrase_match(key, lbl) for key in mapping.recurring_labels)),
        None,
    )
    if raw.links is None:
        return label, None
    link_types = {norm(t) for t in mapping.duplicate_link_types}
    links = [
        DuplicateLink(key=link.other_key, is_copy=link.is_copy)
        for link in raw.links
        if norm(link.link_type) in link_types
    ]
    return label, links


UNRESOLVED = (IssueStatus.OPEN, IssueStatus.IN_PROGRESS)


def canonical_history(
    raw: RawTicket, mapping: ConnectorMapping, final_status: IssueStatus
) -> list[StatusEntry] | None:
    """
    Histórico da ferramenta traduzido para status canônicos, sem repetições seguidas.

    Mesmas regras das transições reconstruídas: um salto direto para Closed de um ticket
    com data de resolução registra o Resolved antes (a correção entra no MTTR); sem data de
    resolução é "fechado sem correção" e fica fora. Se o status atual não aparece no fim do
    histórico (ex.: movido por label), entra uma transição final na última alteração.
    """
    if not raw.history:
        return None
    entries: list[StatusEntry] = []
    for change in sorted(raw.history, key=lambda c: c.at):
        status = mapping.lookup_status(change.raw_status, change.category) or mapping.default_status
        if entries and entries[-1].status == status:
            continue
        if (
            status == IssueStatus.CLOSED
            and raw.resolved_at is not None
            and entries
            and entries[-1].status in UNRESOLVED
        ):
            entries.append(StatusEntry(status=IssueStatus.RESOLVED, at=change.at, actor=change.actor))
        entries.append(StatusEntry(status=status, at=change.at, actor=change.actor))

    if entries[-1].status != final_status:
        at = max(raw.updated_at or entries[-1].at, entries[-1].at)
        entries.append(StatusEntry(status=final_status, at=at, actor=raw.actor))
    return entries


def normalize(raw: RawTicket, mapping: ConnectorMapping) -> IssueIngestPayload:
    status, _ = resolve_status(raw, mapping)
    severity = resolve_severity(raw, mapping)
    history = canonical_history(raw, mapping, status)
    resolved_at, closed_at = raw.resolved_at, raw.closed_at
    if history:
        # Datas derivadas do histórico: primeira resolução (MTTR) e último fechamento, se ainda fechado
        resolved_at = next((e.at for e in history if e.status == IssueStatus.RESOLVED), None)
        closed_at = history[-1].at if status == IssueStatus.CLOSED else None

    found_values = _source_values(raw, mapping.found_in_source)
    found_in = (
        FoundIn.PROD
        if any(phrase_match(p, v) for p in mapping.prod_values for v in found_values)
        else FoundIn.PR
    )

    module_name, module_key, module_url = resolve_module(raw, mapping)
    recurring_label, duplicate_links = resolve_recurrence(raw, mapping)

    if raw.epic is not None and raw.epic.key == raw.external_key:
        # O ticket é o próprio épico (Jira pelo nível na hierarquia, Azure DevOps pelo tipo),
        # qualquer que seja o nome do tipo no idioma da ferramenta
        issue_type = IssueType.EPIC
    elif raw.raw_type:
        issue_type = mapping.type_map.get(norm(raw.raw_type)) or IssueType.from_raw(raw.raw_type)
    elif any(phrase_match(b, label) for b in mapping.bug_labels for label in raw.labels):
        issue_type = IssueType.BUG
    elif mapping.infer_bug_from_signals and (severity is not None or found_in == FoundIn.PROD):
        issue_type = IssueType.BUG
    else:
        issue_type = mapping.default_type

    return IssueIngestPayload(
        external_key=raw.external_key,
        title=raw.title,
        severity=severity or mapping.default_severity,
        status=status,
        found_in=found_in,
        module_name=module_name or mapping.default_module,
        actor=raw.actor,
        created_at=raw.created_at or datetime.now(timezone.utc),
        resolved_at=resolved_at,
        closed_at=closed_at,
        provider=raw.provider,
        project=raw.project,
        issue_type=issue_type,
        assignee=raw.assignee,
        raw_status=raw.raw_status,
        source_url=raw.source_url,
        labels=raw.labels,
        history=history,
        module_key=module_key,
        module_url=module_url,
        module_source=mapping.module_source,
        # Sem épico resolvido, o ticket pode herdar o do pai já gravado (ex.: webhooks)
        parent_key=raw.parent_key if mapping.module_source == "epic" and not module_key else None,
        recurring_label=recurring_label,
        duplicate_links=duplicate_links,
    )
