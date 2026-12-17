from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    RawTicket,
    StatusChange,
    check_response,
    signature_matches,
    display_name,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.mapping import ConnectorMapping

PAGE_SIZE = 100
# Teto do feed de eventos (10 mil eventos); além disso o histórico das issues antigas é reconstruído
MAX_EVENT_PAGES = 100

# Labels de severidade comuns em repositórios; a ordem define a prioridade
LABEL_SEVERITY_MAP = {
    "critical": Severity.CRITICAL,
    "sev1": Severity.CRITICAL,
    "p1": Severity.CRITICAL,
    "blocker": Severity.CRITICAL,
    "high": Severity.HIGH,
    "sev2": Severity.HIGH,
    "p2": Severity.HIGH,
    "low": Severity.LOW,
    "sev4": Severity.LOW,
    "p4": Severity.LOW,
}


class GitHubConfig(BaseModel):
    repo_full_name: str = Field(
        title="Repository",
        min_length=3,
        json_schema_extra={"placeholder": "owner/repository"},
    )
    token: str | None = Field(
        default=None,
        title="Personal access token (optional for public repos)",
        json_schema_extra={"format": "password"},
    )


class GitHubConnector(Connector):
    provider = Provider.GITHUB
    label = "GitHub Issues"
    config_model = GitHubConfig
    supports_webhooks = True
    module_sources = (("labels", "Label with prefix"), ("field:milestone", "Milestone"))

    def default_mapping(self) -> ConnectorMapping:
        return ConnectorMapping(
            status_map={
                "open": IssueStatus.OPEN,
                "closed": IssueStatus.RESOLVED,
                # Fechado como "not planned" não é correção: não entra no MTTR
                "closed (not planned)": IssueStatus.CLOSED,
            },
            status_label_map={"wip": IssueStatus.IN_PROGRESS, "in progress": IssueStatus.IN_PROGRESS},
            severity_source="labels",
            severity_map=LABEL_SEVERITY_MAP,
            # GitHub não tem tipo obrigatório: label de bug ou sinais de severidade/produção indicam defeito
            bug_labels=["bug", "defect", "regression"],
            infer_bug_from_signals=True,
            default_type=IssueType.OTHER,
            # Parte do sistema: label "epic:<nome>" (o GitHub não tem épico); o milestone ("field:milestone") é opção
            module_source="labels",
            module_label_prefix="epic:",
        )

    webhook_setup = (
        "Repository Settings > Webhooks > Add webhook. Payload URL: the URL below. "
        "Content type: application/json. Secret: the secret below. "
        'Events: "Let me select individual events" > Issues.'
    )

    def verify_webhook(self, headers, body: bytes, secret: str) -> bool:
        return signature_matches(secret, body, headers.get("x-hub-signature-256"))

    def webhook_action(self, headers, payload: dict[str, Any]) -> str:
        event = headers.get("x-github-event")
        if event == "ping":
            return "ping"
        if event != "issues":
            return "ignore"
        return "delete" if payload.get("action") == "deleted" else "ticket"

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        action = payload.get("action", "opened")
        issue = payload.get("issue", payload)
        repository = payload.get("repository") or {}
        repo_name = repository.get("name", "repo")

        state = (issue.get("state") or "open").lower()
        closed_at = parse_iso_datetime(issue.get("closed_at"))
        resolved_at = closed_at
        if action == "reopened":
            raw_status = "open"
        elif action == "closed" or state == "closed":
            if issue.get("state_reason") == "not_planned":
                raw_status, resolved_at = "closed (not planned)", None
            else:
                raw_status = "closed"
        else:
            raw_status = "open"

        milestone = (issue.get("milestone") or {}).get("title")

        return RawTicket(
            provider=self.provider,
            external_key=f"GH-{repo_name}-{issue.get('number', 0)}",
            title=issue.get("title", "Untitled GitHub Issue"),
            raw_status=raw_status,
            raw_type=(issue.get("type") or {}).get("name"),
            labels=[
                lbl.get("name", "") if isinstance(lbl, dict) else str(lbl)
                for lbl in issue.get("labels", [])
            ],
            # Campos lidos pelo mapping via "field:<nome>"
            fields={"milestone": milestone} if milestone else {},
            project=repository.get("full_name") or repo_name,
            assignee=display_name(issue.get("assignee")),
            actor=(
                (payload.get("sender") or {}).get("login")
                or (issue.get("user") or {}).get("login")
                or "github-webhook"
            ),
            source_url=issue.get("html_url"),
            created_at=parse_iso_datetime(issue.get("created_at")),
            updated_at=parse_iso_datetime(issue.get("updated_at")),
            resolved_at=resolved_at,
            closed_at=closed_at if raw_status != "open" else None,
        )

    def fetch(
        self,
        config: GitHubConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
        history: bool = False,
        updated_since: datetime | None = None,
    ) -> list[RawTicket]:
        repo = config.repo_full_name.strip().strip("/")
        headers = {"Accept": "application/vnd.github+json"}
        if config.token:
            headers["Authorization"] = f"Bearer {config.token.strip()}"

        with http_client(transport, headers=headers) as client:
            items = self._issues(client, repo, max_results, updated_since)
            events = self._state_events(client, repo) if history else None

        repository = {"name": repo.split("/")[-1], "full_name": repo}
        tickets = []
        for item in items:
            ticket = self.parse_webhook({"issue": item, "repository": repository})
            if events is not None:
                ticket.history = _history(ticket, item, events)
            tickets.append(ticket)
        return tickets

    def _issues(
        self, client: httpx.Client, repo: str, max_results: int, updated_since: datetime | None = None
    ) -> list[dict]:
        # A listagem mistura pull requests: pagina até juntar max_results issues de verdade
        items: list[dict] = []
        page = 1
        params: dict[str, Any] = {"state": "all", "sort": "created", "direction": "desc", "per_page": PAGE_SIZE}
        if updated_since:
            # "since" do GitHub: só issues alteradas a partir dessa data
            params["since"] = updated_since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        while len(items) < max_results:
            res = client.get(f"https://api.github.com/repos/{repo}/issues", params={**params, "page": page})
            check_response(res, "GitHub")
            batch = res.json()
            items.extend(item for item in batch if "pull_request" not in item)
            if len(batch) < PAGE_SIZE:
                break
            page += 1
        return items[:max_results]

    def _state_events(self, client: httpx.Client, repo: str) -> "StateEvents":
        """Fechamentos e reaberturas de todas as issues do repositório (um feed só, paginado)."""
        by_number: dict[int, list[tuple[datetime, str, str | None, str | None]]] = defaultdict(list)
        timestamps: list[datetime] = []
        complete = False
        for page in range(1, MAX_EVENT_PAGES + 1):
            res = client.get(
                f"https://api.github.com/repos/{repo}/issues/events",
                params={"per_page": PAGE_SIZE, "page": page},
            )
            check_response(res, "GitHub")
            batch = res.json()
            for event in batch:
                when = parse_iso_datetime(event.get("created_at"))
                if not when:
                    continue
                timestamps.append(when)
                number = (event.get("issue") or {}).get("number")
                if number is not None and event.get("event") in ("closed", "reopened"):
                    by_number[number].append(
                        (when, event["event"], event.get("state_reason"), (event.get("actor") or {}).get("login"))
                    )
            if len(batch) < PAGE_SIZE:
                complete = True
                break

        # Feed cortado: só dá para confiar no histórico de issues criadas depois do evento mais
        # antigo lido, e só se o feed vem do mais novo para o mais antigo
        covered_from = None
        if not complete and timestamps and timestamps[0] >= timestamps[-1]:
            covered_from = timestamps[-1]
        return StateEvents(by_number, complete, covered_from)


class StateEvents:
    def __init__(self, by_number: dict, complete: bool, covered_from: datetime | None):
        self.by_number = by_number
        self.complete = complete
        self.covered_from = covered_from

    def covers(self, created_at: datetime | None) -> bool:
        if self.complete:
            return True
        return created_at is not None and self.covered_from is not None and created_at >= self.covered_from


def _history(ticket: RawTicket, item: dict, events: StateEvents) -> list[StatusChange] | None:
    if not ticket.created_at or not events.covers(ticket.created_at):
        return None
    history = [StatusChange(at=ticket.created_at, raw_status="open", actor=ticket.actor)]
    changes = sorted(events.by_number.get(item.get("number"), []), key=lambda e: e[0])
    for index, (when, kind, reason, actor) in enumerate(changes):
        if kind == "reopened":
            history.append(StatusChange(at=when, raw_status="open", actor=actor))
            continue
        if reason is None and index == len(changes) - 1 and (item.get("state") or "").lower() == "closed":
            # Evento sem motivo: o motivo atual da issue vale para o último fechamento
            reason = item.get("state_reason")
        raw_status = "closed (not planned)" if reason == "not_planned" else "closed"
        history.append(StatusChange(at=when, raw_status=raw_status, actor=actor))
    return history
