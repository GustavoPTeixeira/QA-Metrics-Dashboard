from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    RawTicket,
    StatusChange,
    basic_auth_password_matches,
    check_response,
    display_name,
    flatten_value,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.mapping import ConnectorMapping


BATCH_SIZE = 200
# Teto do feed de revisões; além disso as transições são reconstruídas
MAX_REVISION_BATCHES = 500


class AzureDevOpsConfig(BaseModel):
    org_url: str = Field(
        title="Organization URL",
        min_length=3,
        json_schema_extra={"placeholder": "https://dev.azure.com/your-org"},
    )
    project: str = Field(title="Project", min_length=1)
    pat: str = Field(title="Personal access token", min_length=1, json_schema_extra={"format": "password"})


class AzureDevOpsConnector(Connector):
    provider = Provider.AZURE_DEVOPS
    label = "Azure DevOps Boards"
    config_model = AzureDevOpsConfig
    supports_webhooks = True

    def default_mapping(self) -> ConnectorMapping:
        return ConnectorMapping(
            status_map={
                "resolved": IssueStatus.RESOLVED,
                "done": IssueStatus.RESOLVED,
                "completed": IssueStatus.RESOLVED,
                "closed": IssueStatus.CLOSED,
                "removed": IssueStatus.CLOSED,
                "active": IssueStatus.IN_PROGRESS,
                "in progress": IssueStatus.IN_PROGRESS,
                "committed": IssueStatus.IN_PROGRESS,
            },
            # Campo padrão do processo Agile/CMMI: "1 - Critical", "2 - High"...
            severity_source="field:Microsoft.VSTS.Common.Severity",
            severity_map={
                "1": Severity.CRITICAL,
                "critical": Severity.CRITICAL,
                "2": Severity.HIGH,
                "high": Severity.HIGH,
                "4": Severity.LOW,
                "low": Severity.LOW,
            },
            default_type=IssueType.BUG,
            module_source="field:area",
        )

    webhook_setup = (
        "Project settings > Service hooks > Create subscription > Web Hooks. "
        "Events: Work item created and Work item updated. URL: the URL below. "
        "Basic authentication: any username, and the secret below as the password."
    )

    def verify_webhook(self, headers, body: bytes, secret: str) -> bool:
        return basic_auth_password_matches(secret, headers.get("authorization"))

    def webhook_action(self, headers, payload: dict[str, Any]) -> str:
        event = payload.get("eventType")
        # "restored" volta da lixeira: grava de novo e tira a marca de removido
        if event in ("workitem.created", "workitem.updated", "workitem.restored"):
            return "ticket"
        return "delete" if event == "workitem.deleted" else "ignore"

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        resource = payload.get("resource", payload)
        work_item_id = resource.get("workItemId") or resource.get("id") or 0
        # "workitem.updated" manda só os campos alterados em "fields"; o item completo vem em "revision"
        if isinstance(resource.get("revision"), dict):
            resource = {**resource["revision"], "_links": resource["revision"].get("_links") or resource.get("_links")}

        # Webhooks de update mandam {"oldValue", "newValue"}; a API manda o valor direto
        fields: dict[str, Any] = {}
        for name, value in (resource.get("fields") or {}).items():
            fields[name] = value["newValue"] if isinstance(value, dict) and "newValue" in value else value

        flat_fields = {}
        for name, value in fields.items():
            flat = flatten_value(value)
            if flat:
                flat_fields[name] = flat
        area_path = str(fields.get("System.AreaPath") or "")
        if area_path:
            flat_fields["area"] = area_path.split("\\")[-1].strip()

        html_link = ((resource.get("_links") or {}).get("html") or {}).get("href")
        api_url = resource.get("url") or ""
        if not html_link and "/_apis/" in api_url:
            # https://dev.azure.com/org/_apis/wit/workItems/42 -> https://dev.azure.com/org/_workitems/edit/42
            html_link = f"{api_url.split('/_apis/')[0]}/_workitems/edit/{work_item_id}"

        tags = str(fields.get("System.Tags") or "")
        actor = display_name(fields.get("System.ChangedBy") or fields.get("System.CreatedBy"))

        return RawTicket(
            provider=self.provider,
            external_key=f"ADO-{work_item_id}",
            title=str(fields.get("System.Title") or "Untitled Azure DevOps Bug"),
            raw_status=str(fields.get("System.State") or "") or None,
            raw_type=fields.get("System.WorkItemType") or None,
            labels=[t.strip() for t in tags.split(";") if t.strip()],
            fields=flat_fields,
            project=fields.get("System.TeamProject") or None,
            assignee=display_name(fields.get("System.AssignedTo")),
            actor=actor or "ado-webhook",
            source_url=html_link,
            created_at=parse_iso_datetime(fields.get("System.CreatedDate")),
            updated_at=parse_iso_datetime(fields.get("System.ChangedDate")),
            resolved_at=parse_iso_datetime(
                fields.get("Microsoft.VSTS.Common.ResolvedDate")
                or fields.get("Microsoft.VSTS.Common.ClosedDate")
            ),
        )

    def fetch(
        self,
        config: AzureDevOpsConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
        history: bool = False,
        updated_since: datetime | None = None,
    ) -> list[RawTicket]:
        org = config.org_url.strip().rstrip("/")
        project = config.project.strip()
        project_path = quote(project, safe="")
        # Aspas simples escapadas: o nome do projeto entra dentro de uma string WIQL
        changed = ""
        if updated_since:
            since = updated_since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            changed = f"AND [System.ChangedDate] >= '{since}' "
        wiql = {
            "query": (
                "SELECT [System.Id] FROM WorkItems "
                f"WHERE [System.TeamProject] = '{project.replace(chr(39), chr(39) * 2)}' "
                f"{changed}"
                "ORDER BY [System.CreatedDate] DESC"
            )
        }
        with http_client(transport, auth=("", config.pat.strip())) as client:
            wiql_res = client.post(
                f"{org}/{project_path}/_apis/wit/wiql",
                # timePrecision: compara a hora, não só o dia, no filtro de ChangedDate
                params={"$top": max_results, "timePrecision": "true", "api-version": "7.1"},
                json=wiql,
            )
            check_response(wiql_res, "Azure DevOps")
            ids = [wi["id"] for wi in wiql_res.json().get("workItems", [])][:max_results]
            if not ids:
                return []

            items = []
            # A API aceita até 200 ids por chamada
            for start in range(0, len(ids), BATCH_SIZE):
                batch_res = client.get(
                    f"{org}/{project_path}/_apis/wit/workitems",
                    params={
                        "ids": ",".join(str(i) for i in ids[start:start + BATCH_SIZE]),
                        "$expand": "Links",
                        "api-version": "7.1",
                    },
                )
                check_response(batch_res, "Azure DevOps")
                items.extend(batch_res.json().get("value", []))

            revisions = self._revisions(client, org, project_path) if history else None

        tickets = []
        for item in items:
            ticket = self.parse_webhook({"resource": item})
            if revisions is not None:
                ticket.history = _history(ticket, revisions.get(item.get("id"), []))
            tickets.append(ticket)
        return tickets

    def _revisions(
        self, client: httpx.Client, org: str, project_path: str
    ) -> dict[int, list[tuple[int, datetime, str, str | None]]] | None:
        """
        Estado de cada revisão de todos os work items do projeto, num feed só (API de reporting).
        None se o feed não terminou dentro do teto: aí as transições são reconstruídas.
        """
        by_id: dict[int, list[tuple[int, datetime, str, str | None]]] = defaultdict(list)
        params = {
            "fields": "System.State,System.ChangedDate,System.ChangedBy",
            "includeLatestOnly": "false",
            "api-version": "7.1",
        }
        for _ in range(MAX_REVISION_BATCHES):
            res = client.get(f"{org}/{project_path}/_apis/wit/reporting/workitemrevisions", params=params)
            check_response(res, "Azure DevOps")
            data = res.json()
            for revision in data.get("values") or []:
                fields = revision.get("fields") or {}
                when = parse_iso_datetime(fields.get("System.ChangedDate"))
                state = fields.get("System.State")
                if revision.get("id") is None or not when or not state:
                    continue
                by_id[revision["id"]].append((revision.get("rev") or 0, when, str(state), _person(fields.get("System.ChangedBy"))))
            token = data.get("continuationToken")
            if data.get("isLastBatch") or not token:
                return by_id
            params = {**params, "continuationToken": token}
        return None


def _person(value: Any) -> str | None:
    # O reporting devolve "Nome <email>"; só o nome vai para o histórico
    name = display_name(value)
    return name.split(" <", 1)[0] if name else None


def _history(
    ticket: RawTicket, revisions: list[tuple[int, datetime, str, str | None]]
) -> list[StatusChange] | None:
    if not revisions:
        return None
    revisions = sorted(revisions)
    history = []
    for _, when, state, actor in revisions:
        # Revisões que não mudam o estado são ignoradas no mapping (status repetido)
        history.append(StatusChange(at=when, raw_status=state, actor=actor))
    if ticket.created_at and ticket.created_at < history[0].at:
        history[0] = StatusChange(at=ticket.created_at, raw_status=history[0].raw_status, actor=history[0].actor)
    return history
