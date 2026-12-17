from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    EpicRef,
    RawTicket,
    StatusChange,
    TicketLink,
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
# Níveis acima do item até o Epic (Task > Story > Feature > Epic, com folga para níveis customizados)
MAX_PARENT_LEVELS = 5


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
    module_sources = (("epic", "Epic"), ("field:area", "Area Path"), ("labels", "Tag with prefix"))
    supports_duplicate_links = True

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
            # Parte do sistema: o Epic acima do item; Area Path ("field:area") e tags continuam como opção
            module_source="epic",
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

        html_link = _html_link(resource, work_item_id)
        parent_id = _parent_id(fields)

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
            # Um Epic é a parte do sistema dele; os demais itens sobem até o Epic no sync
            epic=_epic_ref(work_item_id, fields, html_link),
            parent_key=f"ADO-{parent_id}" if parent_id else None,
            links=_work_item_links(resource),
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
                        # Campos, _links e relações (links com outros itens, ex.: duplicatas)
                        "$expand": "All",
                        "api-version": "7.1",
                    },
                )
                check_response(batch_res, "Azure DevOps")
                items.extend(batch_res.json().get("value", []))

            revisions = self._revisions(client, org, project_path) if history else None
            known = self._ancestors(client, org, items) if mapping.module_source == "epic" else None

        tickets = []
        for item in items:
            ticket = self.parse_webhook({"resource": item})
            # O sync pediu as relações: item sem "relations" não tem links
            ticket.links = ticket.links or []
            if known is not None:
                ticket.epic = _epic_above(item, known)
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

    def _ancestors(self, client: httpx.Client, org: str, items: list[dict]) -> dict[int, dict]:
        """
        Os itens buscados mais os pais deles até o Epic, um nível por vez, em lotes de 200.
        Busca na organização (o Epic pode estar em outro projeto); pais que não voltam ficam de fora.
        """
        known = {item["id"]: item for item in items if item.get("id") is not None}
        level = list(known.values())
        for _ in range(MAX_PARENT_LEVELS):
            parents = {_parent_id(i.get("fields") or {}) for i in level if not _is_epic(i.get("fields") or {})}
            missing = sorted(p for p in parents if p is not None and p not in known)
            level = []
            for start in range(0, len(missing), BATCH_SIZE):
                res = client.get(
                    f"{org}/_apis/wit/workitems",
                    params={
                        "ids": ",".join(str(i) for i in missing[start:start + BATCH_SIZE]),
                        "fields": "System.Title,System.WorkItemType,System.Parent",
                        # Itens apagados ou sem permissão são omitidos em vez de derrubar a busca
                        "errorPolicy": "omit",
                        "api-version": "7.1",
                    },
                )
                if not res.is_success:
                    # Sem acesso aos pais: o item fica com o pai guardado e herda o épico dele, se houver
                    return known
                level.extend(i for i in res.json().get("value") or [] if i and i.get("id") is not None)
            if not level:
                break
            known.update({i["id"]: i for i in level})
        return known


def _html_link(resource: dict, work_item_id: Any) -> str | None:
    """Link humano do item: o "html" dos _links ou, sem ele, montado a partir da URL da API."""
    link = ((resource.get("_links") or {}).get("html") or {}).get("href")
    api_url = resource.get("url") or ""
    if not link and "/_apis/" in api_url:
        # https://dev.azure.com/org/_apis/wit/workItems/42 -> https://dev.azure.com/org/_workitems/edit/42
        link = f"{api_url.split('/_apis/')[0]}/_workitems/edit/{work_item_id}"
    return link


def _work_item_links(resource: dict) -> list[TicketLink] | None:
    """
    Links com outros work items; None se o payload não trouxe as relações (webhook de update).
    "Duplicate Of" (System.LinkTypes.Duplicate-Reverse) fica no item que é a cópia.
    """
    relations = resource.get("relations")
    if not isinstance(relations, list):
        return None
    links = []
    for relation in relations:
        rel, url = str(relation.get("rel") or ""), str(relation.get("url") or "")
        if "/workitems/" not in url.lower():
            continue  # Commits, anexos, hyperlinks...
        # "System.LinkTypes.Duplicate-Reverse" -> tipo "Duplicate", sentido "Reverse"; "Related" não tem sentido
        name, _, direction = rel.rsplit(".", 1)[-1].partition("-")
        links.append(TicketLink(name, f"ADO-{url.rstrip('/').rsplit('/', 1)[-1]}", direction == "Reverse"))
    return links


def _is_epic(fields: dict) -> bool:
    return str(fields.get("System.WorkItemType") or "").strip().lower() == "epic"


def _parent_id(fields: dict) -> int | None:
    """ID do pai (System.Parent), ou None se o item não tem pai."""
    try:
        return int(fields["System.Parent"])
    except (KeyError, TypeError, ValueError):
        return None


def _epic_ref(work_item_id: Any, fields: dict, link: str | None) -> EpicRef | None:
    """O item como épico, se o tipo dele for Epic."""
    if not _is_epic(fields):
        return None
    key = f"ADO-{work_item_id}"
    return EpicRef(key=key, name=str(fields.get("System.Title") or key), url=link)


def _epic_above(item: dict, known: dict[int, dict]) -> EpicRef | None:
    """Sobe pelo System.Parent até achar um Epic, usando só os itens já buscados."""
    current: dict | None = item
    for _ in range(MAX_PARENT_LEVELS + 1):
        if current is None:
            return None
        fields = current.get("fields") or {}
        epic = _epic_ref(current.get("id"), fields, _html_link(current, current.get("id")))
        if epic:
            return epic
        current = known.get(_parent_id(fields))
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
