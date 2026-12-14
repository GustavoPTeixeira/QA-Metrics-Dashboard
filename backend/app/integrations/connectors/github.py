from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    RawTicket,
    check_response,
    display_name,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.mapping import ConnectorMapping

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
            module_source="labels",
            module_label_prefix="module:",
        )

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
            project=repository.get("full_name") or repo_name,
            assignee=display_name(issue.get("assignee")),
            actor=(
                (payload.get("sender") or {}).get("login")
                or (issue.get("user") or {}).get("login")
                or "github-webhook"
            ),
            source_url=issue.get("html_url"),
            created_at=parse_iso_datetime(issue.get("created_at")),
            resolved_at=resolved_at,
            closed_at=closed_at if raw_status != "open" else None,
        )

    def fetch(
        self,
        config: GitHubConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
    ) -> list[RawTicket]:
        repo = config.repo_full_name.strip().strip("/")
        headers = {"Accept": "application/vnd.github+json"}
        if config.token:
            headers["Authorization"] = f"Bearer {config.token.strip()}"

        with http_client(transport, headers=headers) as client:
            # TODO(M2): paginação além de 100 itens
            res = client.get(
                f"https://api.github.com/repos/{repo}/issues",
                params={"state": "all", "per_page": min(max_results, 100)},
            )
            check_response(res, "GitHub")
            items = res.json()

        repository = {"name": repo.split("/")[-1], "full_name": repo}
        return [
            self.parse_webhook({"issue": item, "repository": repository})
            for item in items
            if "pull_request" not in item
        ]
