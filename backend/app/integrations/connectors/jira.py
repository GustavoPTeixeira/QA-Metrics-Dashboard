import math
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider, Severity
from app.integrations.connectors.base import (
    Connector,
    ConnectorError,
    EpicRef,
    RawTicket,
    StatusChange,
    TicketLink,
    check_response,
    signature_matches,
    display_name,
    flatten_value,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.mapping import ConnectorMapping

BASE_FIELDS = [
    "summary", "priority", "status", "components", "labels", "reporter",
    "created", "updated", "resolutiondate", "issuetype", "assignee", "project", "parent",
    # Links com outros tickets: as duplicatas marcam um ticket repetido
    "issuelinks",
]
PAGE_SIZE = 100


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
    # O changelog vem na própria busca
    history_on_incremental = True
    module_sources = (("epic", "Epic"), ("field:components", "Component"), ("labels", "Label with prefix"))
    supports_duplicate_links = True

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
            # Parte do sistema: o épico do ticket; componentes e labels continuam como opção
            module_source="epic",
        )

    webhook_setup = (
        "Jira Settings > System > WebHooks > Create a WebHook. URL: the URL below. "
        "Secret: the secret below. Events: Issue created and Issue updated "
        "(optionally with the same JQL as this connection)."
    )

    def verify_webhook(self, headers, body: bytes, secret: str) -> bool:
        signature = headers.get("x-hub-signature") or headers.get("x-hub-signature-256")
        return signature_matches(secret, body, signature)

    def webhook_action(self, headers, payload: dict[str, Any]) -> str:
        event = payload.get("webhookEvent")
        if not payload.get("issue"):
            return "ignore"
        if event in ("jira:issue_created", "jira:issue_updated"):
            return "ticket"
        return "delete" if event == "jira:issue_deleted" else "ignore"

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        issue = payload.get("issue", payload)
        fields = issue.get("fields", {})
        user = payload.get("user") or fields.get("reporter") or {}
        key = issue.get("key", "JIRA-UNKNOWN")
        status_obj = fields.get("status") or {}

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
            source_url=_browse_url(issue.get("self"), key),
            created_at=parse_iso_datetime(fields.get("created")),
            updated_at=parse_iso_datetime(fields.get("updated")),
            resolved_at=parse_iso_datetime(fields.get("resolutiondate")),
            epic=_epic_of(issue),
            parent_key=(fields.get("parent") or {}).get("key"),
            links=_links_of(fields),
        )

    def fetch(
        self,
        config: JiraConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
        history: bool = False,
        updated_since: datetime | None = None,
    ) -> list[RawTicket]:
        raw_url = config.base_url.strip()
        if not raw_url.startswith(("http://", "https://")):
            raw_url = f"https://{raw_url}"
        parsed = urlparse(raw_url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        project_key = config.project_key.strip().upper()

        # Campos customizados usados pelo mapping (ex.: severidade em customfield_10042)
        fields = BASE_FIELDS + sorted(mapping.referenced_fields() - set(BASE_FIELDS))
        jql = config.jql or f'project = "{project_key}" ORDER BY created DESC'
        if updated_since:
            jql = with_updated_since(jql, updated_since)
        params: dict[str, Any] = {
            "jql": jql,
            "maxResults": min(max_results, PAGE_SIZE),
            "fields": ",".join(fields),
        }
        if history:
            params["expand"] = "changelog"

        with http_client(
            transport,
            auth=(config.email.strip(), config.api_token.strip()),
            headers={"Accept": "application/json"},
            follow_redirects=True,
        ) as client:
            issues = self._search(client, base, params, max_results)
            categories = self._status_categories(client, base) if history else {}
            tickets = []
            for raw in issues:
                ticket = self.parse_webhook({"issue": raw})
                if history:
                    ticket.history = self._history(client, base, raw, ticket, categories)
                tickets.append(ticket)
            if mapping.module_source == "epic":
                self._epics_from_parents(client, base, issues, tickets)
        return tickets

    def _epics_from_parents(
        self, client: httpx.Client, base: str, issues: list[dict], tickets: list[RawTicket]
    ) -> None:
        """
        Sub-tasks: o pai é uma story e o épico é o pai dela. Usa as stories que vieram
        na busca e pede as que faltam em lotes de 100 (as que o usuário não vê não voltam).
        """
        by_key = {raw.get("key"): raw for raw in issues}
        missing = sorted({
            t.parent_key for t in tickets if t.epic is None and t.parent_key and t.parent_key not in by_key
        })
        for start in range(0, len(missing), PAGE_SIZE):
            res = client.post(
                f"{base}/rest/api/3/issue/bulkfetch",
                json={"issueIdsOrKeys": missing[start:start + PAGE_SIZE], "fields": ["summary", "issuetype", "parent"]},
            )
            if not res.is_success:
                # Jira sem busca em lote: o sub-task herda o épico do pai já gravado, se houver
                break
            for raw in _json(res, base).get("issues") or []:
                by_key[raw.get("key")] = raw
        for ticket in tickets:
            if ticket.epic is None and ticket.parent_key in by_key:
                ticket.epic = _epic_of(by_key[ticket.parent_key])

    def _search(self, client: httpx.Client, base: str, params: dict[str, Any], max_results: int) -> list[dict]:
        """Pagina a busca: /search/jql (token) no Jira Cloud atual, /search (offset) nos antigos."""
        url = f"{base}/rest/api/3/search/jql"
        res = client.get(url, params=params)
        legacy = res.status_code == 404
        if legacy:
            url = f"{base}/rest/api/3/search"
            res = client.get(url, params=params)
        _require_login(res)

        issues: list[dict] = []
        while True:
            check_response(res, "Jira")
            data = _json(res, base)
            page = data.get("issues") or []
            issues.extend(page)
            if len(issues) >= max_results or not page:
                break
            if legacy:
                start = data.get("startAt", 0) + len(page)
                if start >= data.get("total", 0):
                    break
                res = client.get(url, params={**params, "startAt": start})
            else:
                token = data.get("nextPageToken")
                if not token or data.get("isLast"):
                    break
                res = client.get(url, params={**params, "nextPageToken": token})
        return issues[:max_results]

    def _status_categories(self, client: httpx.Client, base: str) -> dict[str, str]:
        """Categoria de cada status pelo nome, para mapear status customizados do histórico."""
        res = client.get(f"{base}/rest/api/3/status")
        if not res.is_success:
            # Sem permissão para listar status: o histórico usa só os nomes
            return {}
        categories = {}
        for status_obj in _json(res, base) or []:
            name = (status_obj.get("name") or "").strip().lower()
            key = (status_obj.get("statusCategory") or {}).get("key")
            if name and key:
                categories[name] = key
        return categories

    def _changelog(self, client: httpx.Client, base: str, raw: dict) -> list[dict]:
        changelog = raw.get("changelog") or {}
        histories = list(changelog.get("histories") or [])
        if len(histories) >= changelog.get("total", len(histories)):
            return histories
        # A busca traz até 100 entradas por ticket; o resto vem do endpoint do changelog
        histories, start = [], 0
        while True:
            res = client.get(
                f"{base}/rest/api/3/issue/{raw['key']}/changelog",
                params={"startAt": start, "maxResults": PAGE_SIZE},
            )
            check_response(res, "Jira")
            data = _json(res, base)
            page = data.get("values") or []
            histories.extend(page)
            start += len(page)
            if not page or data.get("isLast") or start >= data.get("total", 0):
                return histories

    def _history(
        self, client: httpx.Client, base: str, raw: dict, ticket: RawTicket, categories: dict[str, str]
    ) -> list[StatusChange] | None:
        if not ticket.created_at:
            return None
        changes = []
        for entry in self._changelog(client, base, raw):
            when = parse_iso_datetime(entry.get("created"))
            if not when:
                continue
            for item in entry.get("items") or []:
                if (item.get("fieldId") or item.get("field")) == "status":
                    changes.append((when, item.get("fromString"), item.get("toString"), display_name(entry.get("author"))))
        changes.sort(key=lambda c: c[0])

        def change(at: datetime, name: str | None, actor: str | None = None) -> StatusChange:
            category = categories.get((name or "").strip().lower())
            if name == ticket.raw_status:
                category = category or ticket.status_category
            return StatusChange(at=at, raw_status=name, category=category, actor=actor)

        # Status inicial: de onde saiu a primeira mudança; sem mudanças, o atual
        initial = changes[0][1] if changes else ticket.raw_status
        history = [change(ticket.created_at, initial, ticket.actor)]
        history += [change(when, to_name, actor) for when, _, to_name, actor in changes]
        return history


def with_updated_since(jql: str, since: datetime) -> str:
    """
    Restringe a JQL aos tickets alterados desde `since`. Usa minutos relativos ("-45m"):
    datas absolutas na JQL são lidas no fuso do usuário do Jira, que não sabemos qual é.
    """
    minutes = max(1, math.ceil((datetime.now(timezone.utc) - since).total_seconds() / 60))
    clause = f'updated >= "-{minutes}m"'
    order = re.search(r"\border\s+by\b", jql, flags=re.IGNORECASE)
    where, order_by = (jql[: order.start()], jql[order.start():]) if order else (jql, "")
    where = where.strip()
    combined = f"({where}) AND {clause}" if where else clause
    return f"{combined} {order_by.strip()}".strip()


def _browse_url(api_url: str | None, key: str) -> str | None:
    """Link humano do ticket: o "self" aponta para a API (…/rest/api/3/issue/10001)."""
    if not api_url:
        return None
    parsed = urlparse(api_url)
    return f"{parsed.scheme}://{parsed.netloc}/browse/{key}"


def _is_epic(issue: dict) -> bool:
    """Épico pelo nível na hierarquia (1), que não depende do nome nem do idioma do site."""
    issue_type = (issue.get("fields") or {}).get("issuetype") or {}
    level = issue_type.get("hierarchyLevel")
    if level is None:
        return (issue_type.get("name") or "").strip().lower() == "epic"
    return level == 1


def _epic_of(issue: dict) -> EpicRef | None:
    """O próprio ticket, se ele for um épico, ou o pai, se o pai for um épico."""
    for candidate in (issue, (issue.get("fields") or {}).get("parent")):
        if candidate and candidate.get("key") and _is_epic(candidate):
            key = candidate["key"]
            return EpicRef(
                key=key,
                name=(candidate.get("fields") or {}).get("summary") or key,
                url=_browse_url(candidate.get("self") or issue.get("self"), key),
            )
    return None


def _links_of(fields: dict) -> list[TicketLink] | None:
    """Links do ticket com outros; None se a resposta não trouxe o campo (ex.: webhook sem ele)."""
    if "issuelinks" not in fields:
        return None
    links = []
    for link in fields.get("issuelinks") or []:
        link_type = (link.get("type") or {}).get("name")
        # "outwardIssue": este ticket "duplicates" o outro, é a cópia; "inwardIssue": o contrário
        for side, is_copy in (("outwardIssue", True), ("inwardIssue", False)):
            other = (link.get(side) or {}).get("key")
            if link_type and other:
                links.append(TicketLink(link_type, other, is_copy))
    return links


def _require_login(res: httpx.Response) -> None:
    """
    Com email/token recusados o Jira Cloud não devolve erro: responde como visitante anônimo
    (HTTP 200, busca vazia) e só avisa no header. Sem esta checagem o sync dá "ok" com 0 tickets.
    """
    reason = res.headers.get("x-seraph-loginreason", "")
    if "AUTHENTICATION_DENIED" in reason:
        raise ConnectorError(
            "Jira is asking for a CAPTCHA after failed sign-ins. "
            "Sign in to Jira once in the browser, then try again."
        )
    if "AUTHENTICATED_FAILED" in reason:
        raise ConnectorError(
            "Jira didn't accept the email and API token, so it answered as a visitor without access. "
            "Use the email of the Atlassian account that created the token, "
            'and a token made with "Create API token" (without scopes).'
        )


def _json(res: httpx.Response, base: str) -> Any:
    try:
        return res.json()
    except ValueError as exc:
        raise ConnectorError(
            f"Jira did not return valid JSON from {base}. Check your Jira URL and API token."
        ) from exc
