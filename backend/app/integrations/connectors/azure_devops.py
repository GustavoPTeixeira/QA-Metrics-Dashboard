from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    RawTicket,
    check_response,
    display_name,
    flatten_value,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.mapping import ConnectorMapping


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

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        resource = payload.get("resource", payload)
        work_item_id = resource.get("workItemId") or resource.get("id") or 0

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
    ) -> list[RawTicket]:
        org = config.org_url.strip().rstrip("/")
        project = config.project.strip()
        project_path = quote(project, safe="")
        # Aspas simples escapadas: o nome do projeto entra dentro de uma string WIQL
        wiql = {
            "query": (
                "SELECT [System.Id] FROM WorkItems "
                f"WHERE [System.TeamProject] = '{project.replace(chr(39), chr(39) * 2)}' "
                "ORDER BY [System.CreatedDate] DESC"
            )
        }
        with http_client(transport, auth=("", config.pat.strip())) as client:
            wiql_res = client.post(f"{org}/{project_path}/_apis/wit/wiql?api-version=7.1", json=wiql)
            check_response(wiql_res, "Azure DevOps")
            work_items = wiql_res.json().get("workItems", [])[:max_results]
            if not work_items:
                return []

            ids = ",".join(str(wi["id"]) for wi in work_items)
            batch_res = client.get(
                f"{org}/{project_path}/_apis/wit/workitems",
                params={"ids": ids, "$expand": "Links", "api-version": "7.1"},
            )
            check_response(batch_res, "Azure DevOps")
            items = batch_res.json().get("value", [])

        return [self.parse_webhook({"resource": item}) for item in items]
