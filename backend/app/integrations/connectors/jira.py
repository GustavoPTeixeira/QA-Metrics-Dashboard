from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    ConnectorError,
    RawTicket,
    check_response,
    display_name,
    flatten_value,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.mapping import ConnectorMapping

BASE_FIELDS = [
    "summary", "priority", "status", "components", "labels", "reporter",
    "created", "resolutiondate", "issuetype", "assignee", "project",
]


class JiraConfig(BaseModel):
    base_url: str = Field(
        title="Jira URL",
        min_length=3,
        json_schema_extra={"placeholder": "https://your-company.atlassian.net"},
    )
    email: str = Field(title="Atlassian email", min_length=3, json_schema_extra={"format": "email"})
    api_token: str = Field(title="API token", min_length=1, json_schema_extra={"format": "password"})
    project_key: str = Field(title="Project key", min_length=1, json_schema_extra={"placeholder": "SHOP"})
    jql: str | None = Field(
        default=None,
        title="JQL filter (optional)",
        json_schema_extra={"placeholder": 'project = SHOP AND type = Bug'},
    )


class JiraConnector(Connector):
    provider = Provider.JIRA
    label = "Jira Cloud"
    config_model = JiraConfig
    supports_webhooks = True

    def default_mapping(self) -> ConnectorMapping:
        return ConnectorMapping(
            status_map={
                "resolved": IssueStatus.RESOLVED,
                "done": IssueStatus.RESOLVED,
                "fixed": IssueStatus.RESOLVED,
                "concluído": IssueStatus.RESOLVED,
                "resolvido": IssueStatus.RESOLVED,
                "closed": IssueStatus.CLOSED,
                "fechado": IssueStatus.CLOSED,
                "in progress": IssueStatus.IN_PROGRESS,
                "in review": IssueStatus.IN_PROGRESS,
                "em andamento": IssueStatus.IN_PROGRESS,
            },
            # Status com nome customizado caem na categoria do próprio Jira
            status_category_map={
                "done": IssueStatus.RESOLVED,
                "indeterminate": IssueStatus.IN_PROGRESS,
                "new": IssueStatus.OPEN,
            },
            severity_source="field:priority",
            severity_map={
                "highest": Severity.CRITICAL,
                "blocker": Severity.CRITICAL,
                "critical": Severity.CRITICAL,
                "high": Severity.HIGH,
                "medium": Severity.MEDIUM,
                "low": Severity.LOW,
                "lowest": Severity.LOW,
            },
            # Payload sem issuetype mantém o comportamento anterior (bug)
            default_type=IssueType.BUG,
            module_source="field:components",
        )

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        issue = payload.get("issue", payload)
        fields = issue.get("fields", {})
        user = payload.get("user") or fields.get("reporter") or {}
        key = issue.get("key", "JIRA-UNKNOWN")
        status_obj = fields.get("status") or {}

        # "self" aponta para a API (…/rest/api/3/issue/10001); o link humano é /browse/KEY
        source_url = None
        if issue.get("self"):
            parsed = urlparse(issue["self"])
            source_url = f"{parsed.scheme}://{parsed.netloc}/browse/{key}"

        flat_fields = {}
        for name, value in fields.items():
            flat = flatten_value(value)
            if flat:
                flat_fields[name] = flat

        return RawTicket(
            provider=self.provider,
            external_key=key,
            title=fields.get("summary", "Untitled Jira Issue"),
            raw_status=status_obj.get("name") or None,
            status_category=(status_obj.get("statusCategory") or {}).get("key"),
            raw_type=(fields.get("issuetype") or {}).get("name"),
            labels=[str(label) for label in (fields.get("labels") or [])],
            fields=flat_fields,
            project=(fields.get("project") or {}).get("key") or key.rsplit("-", 1)[0],
            assignee=display_name(fields.get("assignee")),
            actor=user.get("displayName") or user.get("name") or "jira-sync",
            source_url=source_url,
            created_at=parse_iso_datetime(fields.get("created")),
            resolved_at=parse_iso_datetime(fields.get("resolutiondate")),
        )

    def fetch(
        self,
        config: JiraConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
    ) -> list[RawTicket]:
        raw_url = config.base_url.strip()
        if not raw_url.startswith(("http://", "https://")):
            raw_url = f"https://{raw_url}"
        parsed = urlparse(raw_url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        project_key = config.project_key.strip().upper()

        # Campos customizados usados pelo mapping (ex.: severidade em customfield_10042)
        fields = BASE_FIELDS + sorted(mapping.referenced_fields() - set(BASE_FIELDS))
        params = {
            "jql": config.jql or f'project = "{project_key}" ORDER BY created DESC',
            "maxResults": max_results,
            "fields": ",".join(fields),
        }
        with http_client(
            transport,
            auth=(config.email.strip(), config.api_token.strip()),
            headers={"Accept": "application/json"},
            follow_redirects=True,
        ) as client:
            res = client.get(f"{base}/rest/api/3/search/jql", params=params)
            if res.status_code == 404:
                res = client.get(f"{base}/rest/api/3/search", params=params)
            check_response(res, "Jira")
            try:
                data = res.json()
            except ValueError as exc:
                raise ConnectorError(
                    f"Jira did not return valid JSON from {base}. Check your Jira URL and API token."
                ) from exc

        return [self.parse_webhook({"issue": raw}) for raw in data.get("issues", [])]
