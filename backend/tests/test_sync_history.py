"""M2 slice 2: paginação, histórico real de status, guard de SSRF e alertas em import em lote."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.api.connectors import process_ticket
from app.db.models import Issue, IssueTransition
from app.domain.enums import FoundIn, IssueStatus, Provider, Severity
from app.domain.schemas import IssueIngestPayload, StatusEntry
from app.integrations.connectors import ConnectorError, get_connector, normalize
from app.integrations.connectors import azure_devops as ado_module
from app.integrations.connectors import github as github_module
from app.integrations.connectors import trello as trello_module
from app.integrations.connectors.azure_devops import AzureDevOpsConfig
from app.integrations.connectors.base import check_host, http_client
from app.integrations.connectors.github import GitHubConfig
from app.integrations.connectors.jira import JiraConfig
from app.integrations.connectors.trello import TrelloConfig
from app.metrics.defects import calculate_reopen_rate

from test_connectors import API_HEADERS, client  # noqa: F401
from test_connectors import TRELLO_CONFIG as SAVED_TRELLO_CONFIG

O, P, R, C = IssueStatus.OPEN, IssueStatus.IN_PROGRESS, IssueStatus.RESOLVED, IssueStatus.CLOSED


def _dt(day: int, month: int = 11) -> datetime:
    return datetime(2026, month, day, 12, tzinfo=timezone.utc)


def _iso(day: int, month: int = 11) -> str:
    return _dt(day, month).isoformat().replace("+00:00", "Z")


def _statuses(history):
    return [e.status for e in history]


# ---------------------------------------------------------------- Jira

JIRA_BASE = "https://acme.atlassian.net"
JIRA_CONFIG = JiraConfig(base_url=JIRA_BASE, email="qa@acme.io", api_token="jira-token", project_key="SHOP")


def _jira_ts(day: int) -> str:
    # Formato real do Jira: offset sem ":"
    return _dt(day).strftime("%Y-%m-%dT%H:%M:%S.000+0000")


def _change(day: int, frm: str, to: str) -> dict:
    return {
        "created": _jira_ts(day),
        "author": {"displayName": "Ana QA"},
        "items": [{"field": "status", "fieldId": "status", "fromString": frm, "toString": to}],
    }


def _jira_issue(key, status, category, created, histories, total=None, resolved=None):
    return {
        "key": key,
        "self": f"{JIRA_BASE}/rest/api/3/issue/{key}",
        "fields": {
            "summary": f"{key} title",
            "status": {"name": status, "statusCategory": {"key": category}},
            "issuetype": {"name": "Bug"},
            "priority": {"name": "High"},
            "project": {"key": "SHOP"},
            "created": _jira_ts(created),
            "updated": _jira_ts(created + 6),
            "resolutiondate": _jira_ts(resolved) if resolved else None,
        },
        "changelog": {"startAt": 0, "total": total or len(histories), "histories": histories},
    }


SHOP1_CHANGES = [
    _change(2, "To Do", "In Progress"),
    _change(3, "In Progress", "Done"),
    _change(4, "Done", "Reopened"),
    _change(6, "Reopened", "Done"),
]


def jira_api(seen: list[httpx.Request], legacy: bool = False):
    issues = [
        # Changelog com mais entradas do que a busca devolve: o resto vem de /changelog
        _jira_issue("SHOP-1", "Done", "done", 1, SHOP1_CHANGES[:2], total=4, resolved=6),
        _jira_issue("SHOP-2", "Closed", "done", 1, [_change(5, "To Do", "Closed")], resolved=5),
        _jira_issue("SHOP-3", "To Do", "new", 7, []),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path, params = request.url.path, request.url.params
        if path == "/rest/api/3/search/jql":
            if legacy:
                return httpx.Response(404)
            if params.get("nextPageToken") == "p2":
                return httpx.Response(200, json={"issues": issues[2:], "isLast": True})
            return httpx.Response(200, json={"issues": issues[:2], "nextPageToken": "p2", "isLast": False})
        if path == "/rest/api/3/search":
            start = int(params.get("startAt", 0))
            return httpx.Response(200, json={"issues": issues[start:start + 2], "startAt": start, "total": 3})
        if path == "/rest/api/3/issue/SHOP-1/changelog":
            start = int(params["startAt"])
            return httpx.Response(
                200, json={"values": SHOP1_CHANGES[start:start + 2], "startAt": start, "total": 4, "isLast": start >= 2}
            )
        if path == "/rest/api/3/status":
            return httpx.Response(200, json=[
                {"name": "To Do", "statusCategory": {"key": "new"}},
                {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
                {"name": "Done", "statusCategory": {"key": "done"}},
                {"name": "Reopened", "statusCategory": {"key": "new"}},
                {"name": "Closed", "statusCategory": {"key": "done"}},
            ])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_jira_paginates_and_imports_full_changelog():
    jira = get_connector("jira")
    seen: list[httpx.Request] = []
    tickets = jira.fetch(JIRA_CONFIG, jira.default_mapping(), 10, transport=jira_api(seen), history=True)

    assert [t.external_key for t in tickets] == ["SHOP-1", "SHOP-2", "SHOP-3"]
    searches = [r for r in seen if r.url.path.endswith("/search/jql")]
    assert len(searches) == 2 and all(r.url.params["expand"] == "changelog" for r in searches)
    assert sum(r.url.path.endswith("/changelog") for r in seen) == 2

    by_key = {t.external_key: normalize(t, jira.default_mapping()) for t in tickets}
    shop1 = by_key["SHOP-1"]
    # "Reopened" é um status customizado: a categoria vem de /status
    assert _statuses(shop1.history) == [O, P, R, O, R]
    assert [e.at for e in shop1.history] == [_dt(1), _dt(2), _dt(3), _dt(4), _dt(6)]
    assert shop1.resolved_at == _dt(3)  # primeira resolução, para o MTTR
    assert shop1.history[1].actor == "Ana QA"

    # Salto direto para Closed com resolução: a correção entra no MTTR
    assert _statuses(by_key["SHOP-2"].history) == [O, R, C]
    assert _statuses(by_key["SHOP-3"].history) == [O]


def test_jira_respects_max_results_and_preview_skips_history():
    jira = get_connector("jira")
    seen: list[httpx.Request] = []
    tickets = jira.fetch(JIRA_CONFIG, jira.default_mapping(), 2, transport=jira_api(seen))

    assert len(tickets) == 2 and all(t.history is None for t in tickets)
    assert [r.url.path for r in seen] == ["/rest/api/3/search/jql"]
    assert "expand" not in seen[0].url.params


def test_jira_legacy_search_paginates_by_offset():
    jira = get_connector("jira")
    seen: list[httpx.Request] = []
    tickets = jira.fetch(JIRA_CONFIG, jira.default_mapping(), 10, transport=jira_api(seen, legacy=True))

    assert len(tickets) == 3
    assert [r.url.params.get("startAt") for r in seen if r.url.path == "/rest/api/3/search"] == [None, "2"]


def test_imported_history_drives_reopen_rate(client, monkeypatch):
    seen: list[httpx.Request] = []
    monkeypatch.setattr(
        "app.integrations.connectors.jira.http_client",
        lambda transport=None, **kw: http_client(jira_api(seen), **kw),
    )
    body = {"config": JIRA_CONFIG.model_dump(), "max_results": 10}
    res = client.post("/api/connectors/jira/sync", json=body, headers=API_HEADERS)
    assert res.status_code == 200, res.text
    assert res.json()["with_history"] == 3

    with client.session_factory() as session:
        reopen = calculate_reopen_rate(session, window_days=60, as_of=_dt(1, 12))
        assert (reopen.resolved_count, reopen.reopened_count) == (2, 1)


# ---------------------------------------------------------------- GitHub

GITHUB_CONFIG = GitHubConfig(repo_full_name="acme/shop", token="gh-token")


def _gh_issue(number: int, created: int, state="open", reason=None, closed=None, pr=False) -> dict:
    item = {
        "number": number,
        "title": f"Issue {number}",
        "state": state,
        "state_reason": reason,
        "labels": [{"name": "bug"}],
        "html_url": f"https://github.com/acme/shop/issues/{number}",
        "created_at": _iso(created),
        "updated_at": _iso(created),
        "closed_at": _iso(closed) if closed else None,
        "user": {"login": "reporter"},
    }
    if pr:
        item["pull_request"] = {"url": "..."}
    return item


def github_api(seen: list[httpx.Request], events_pages: list[list[dict]]):
    # Página 1: 99 issues + 1 PR (cheia); página 2: as duas mais antigas
    page1 = [_gh_issue(n, 20) for n in range(101, 2, -1)] + [_gh_issue(999, 20, pr=True)]
    page2 = [
        _gh_issue(2, 15),
        _gh_issue(1, 1, state="closed", reason="not_planned", closed=5),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        page = int(request.url.params.get("page", 1))
        if request.url.path == "/repos/acme/shop/issues":
            return httpx.Response(200, json=page1 if page == 1 else page2)
        if request.url.path == "/repos/acme/shop/issues/events":
            return httpx.Response(200, json=events_pages[page - 1] if page <= len(events_pages) else [])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _gh_event(number: int, kind: str, day: int, reason=None) -> dict:
    return {"event": kind, "created_at": _iso(day), "state_reason": reason,
            "actor": {"login": "dev"}, "issue": {"number": number}}


def test_github_paginates_without_pull_requests_and_imports_reopens():
    github = get_connector("github")
    seen: list[httpx.Request] = []
    events = [[
        _gh_event(1, "closed", 5),  # sem motivo: vale o motivo atual da issue (not planned)
        _gh_event(1, "reopened", 4),
        _gh_event(1, "labeled", 3),
        _gh_event(1, "closed", 3, reason="completed"),
    ]]
    tickets = github.fetch(GITHUB_CONFIG, github.default_mapping(), 500, transport=github_api(seen, events), history=True)

    assert len(tickets) == 101
    assert not any(t.external_key == "GH-shop-999" for t in tickets)
    assert all(r.headers["Authorization"] == "Bearer gh-token" for r in seen)

    first = normalize(next(t for t in tickets if t.external_key == "GH-shop-1"), github.default_mapping())
    # Corrigida, reaberta e depois fechada como "not planned" (sem nova correção)
    assert _statuses(first.history) == [O, R, O, C]
    assert first.resolved_at == _dt(3) and first.closed_at == _dt(5)

    # max_results menor: uma página só, sem histórico no preview
    seen.clear()
    assert len(github.fetch(GITHUB_CONFIG, github.default_mapping(), 50, transport=github_api(seen, events))) == 50
    assert [r.url.path for r in seen] == ["/repos/acme/shop/issues"]


def test_github_truncated_event_feed_only_trusts_recent_issues(monkeypatch):
    monkeypatch.setattr(github_module, "MAX_EVENT_PAGES", 1)
    github = get_connector("github")
    # Feed cheio (100 eventos, do mais novo para o mais antigo) indo até o dia 11
    events = [[_gh_event(500, "labeled", 30 - i // 5) for i in range(100)]]
    tickets = github.fetch(GITHUB_CONFIG, github.default_mapping(), 500, transport=github_api([], events), history=True)

    by_key = {t.external_key: t for t in tickets}
    assert by_key["GH-shop-1"].history is None  # criada no dia 1, antes do feed: reconstruída
    assert by_key["GH-shop-2"].history is not None  # criada no dia 15, coberta


# ---------------------------------------------------------------- Azure DevOps

ADO_CONFIG = AzureDevOpsConfig(org_url="https://dev.azure.com/acme", project="Shop", pat="ado-pat")


def ado_api(seen: list[httpx.Request]):
    revisions = [
        (1, 1, "New", 1), (1, 2, "Active", 2), (1, 3, "Active", 2),  # rev 3: só mudou o título
        (1, 4, "Resolved", 3), (1, 5, "Active", 4), (1, 6, "Closed", 5),
    ]

    def revision(item_id, rev, state, day):
        return {"id": item_id, "rev": rev, "fields": {
            "System.State": state, "System.ChangedDate": _iso(day), "System.ChangedBy": "Bia Dev <bia@acme.io>"}}

    def item(item_id):
        fields = {
            "System.Title": f"Bug {item_id}", "System.State": "New", "System.WorkItemType": "Bug",
            "System.CreatedDate": _iso(1), "System.ChangedDate": _iso(1), "System.TeamProject": "Shop",
        }
        if item_id == 1:
            fields.update({"System.State": "Closed", "System.ChangedDate": _iso(5),
                           "Microsoft.VSTS.Common.ResolvedDate": _iso(3), "Microsoft.VSTS.Common.ClosedDate": _iso(5)})
        return {"id": item_id, "fields": fields}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path, params = request.url.path, request.url.params
        if path.endswith("/_apis/wit/wiql"):
            return httpx.Response(200, json={"workItems": [{"id": i} for i in range(1, 251)]})
        if path.endswith("/_apis/wit/workitems"):
            ids = [int(i) for i in params["ids"].split(",")]
            return httpx.Response(200, json={"value": [item(i) for i in ids]})
        if path.endswith("/_apis/wit/reporting/workitemrevisions"):
            if params.get("continuationToken") == "c2":
                return httpx.Response(200, json={"values": [revision(*r) for r in revisions[3:]], "isLastBatch": True})
            return httpx.Response(200, json={
                "values": [revision(*r) for r in revisions[:3]], "isLastBatch": False, "continuationToken": "c2"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_azure_devops_batches_work_items_and_reads_revision_feed():
    ado = get_connector("azure-devops")
    seen: list[httpx.Request] = []
    tickets = ado.fetch(ADO_CONFIG, ado.default_mapping(), 300, transport=ado_api(seen), history=True)

    assert len(tickets) == 250
    batches = [r for r in seen if r.url.path.endswith("/workitems")]
    assert [len(r.url.params["ids"].split(",")) for r in batches] == [200, 50]
    assert sum(r.url.path.endswith("/workitemrevisions") for r in seen) == 2
    assert next(r for r in seen if r.url.path.endswith("/wiql")).url.params["$top"] == "300"

    bug1 = normalize(next(t for t in tickets if t.external_key == "ADO-1"), ado.default_mapping())
    # Resolved -> Active é reabertura; o fechamento com data de resolução registra o Resolved antes
    assert _statuses(bug1.history) == [O, P, R, P, R, C]
    assert bug1.history[1].actor == "Bia Dev"
    assert bug1.resolved_at == _dt(3)
    # Itens sem revisões no feed ficam com as transições reconstruídas
    assert next(t for t in tickets if t.external_key == "ADO-2").history is None


def test_azure_devops_stops_history_at_the_batch_cap(monkeypatch):
    monkeypatch.setattr(ado_module, "MAX_REVISION_BATCHES", 1)
    ado = get_connector("azure-devops")
    tickets = ado.fetch(ADO_CONFIG, ado.default_mapping(), 10, transport=ado_api([]), history=True)
    assert all(t.history is None for t in tickets)


# ---------------------------------------------------------------- Trello

TRELLO_CONFIG = TrelloConfig(board="AbCd1234", api_key="key", token="token")
LISTS = [{"id": "L1", "name": "Backlog"}, {"id": "L2", "name": "Doing"},
         {"id": "L3", "name": "Ready for QA"}, {"id": "L4", "name": "Done"}]


def _card_id(day: int, n: int) -> str:
    return f"{int(_dt(day).timestamp()):08x}{n:016x}"


def trello_api(seen: list[httpx.Request]):
    old_card, new_card = _card_id(1, 1), _card_id(10, 2)
    cards = [
        {"id": new_card, "name": "Recent", "idList": "L4", "closed": True, "shortLink": "new2",
         "dateLastActivity": _iso(16), "labels": [{"name": "bug"}], "idMembers": []},
        {"id": old_card, "name": "Old", "idList": "L1", "closed": False, "shortLink": "old1",
         "dateLastActivity": _iso(2), "labels": [{"name": "bug"}], "idMembers": []},
    ]

    def move(day, card, before, after):
        return {"id": f"a{day:02d}", "type": "updateCard", "date": _iso(day),
                "memberCreator": {"fullName": "Caio QA"},
                "data": {"card": {"id": card}, "listBefore": {"id": before}, "listAfter": {"id": after}}}

    # Da mais nova para a mais antiga, como a API devolve
    actions = [
        {"id": "a15", "type": "updateCard", "date": _iso(15),
         "data": {"card": {"id": new_card, "closed": True}, "old": {"closed": False}}},
        move(14, new_card, "L3", "L4"),
        move(13, new_card, "L2", "L3"),
        move(12, new_card, "L3", "L2"),  # QA devolveu: reabertura
        move(11, new_card, "L2", "L3"),
        {"id": "a10", "type": "createCard", "date": _iso(10), "data": {"card": {"id": new_card}, "list": {"id": "L2"}}},
        {"id": "a02", "type": "createCard", "date": _iso(2), "data": {"card": {"id": old_card}, "list": {"id": "L1"}}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path, params = request.url.path, request.url.params
        if path == "/1/boards/AbCd1234":
            return httpx.Response(200, json={"name": "QA", "url": "https://trello.com/b/AbCd1234"})
        if path.endswith("/lists"):
            return httpx.Response(200, json=LISTS)
        if path.endswith("/members"):
            return httpx.Response(200, json=[])
        if path.endswith("/cards/all"):
            return httpx.Response(200, json=cards)
        if path.endswith("/actions"):
            remaining = actions
            if params.get("before"):
                index = next(i for i, a in enumerate(actions) if a["id"] == params["before"])
                remaining = actions[index + 1:]
            return httpx.Response(200, json=remaining[: int(params["limit"])])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_trello_pages_actions_and_rebuilds_card_history(monkeypatch):
    monkeypatch.setattr(trello_module, "ACTION_PAGE", 3)
    trello = get_connector("trello")
    seen: list[httpx.Request] = []
    tickets = trello.fetch(TRELLO_CONFIG, trello.default_mapping(), 10, transport=trello_api(seen), history=True)

    befores = [r.url.params.get("before") for r in seen if r.url.path.endswith("/actions")]
    assert befores == [None, "a13", "a10"]

    recent = normalize(next(t for t in tickets if t.external_key == "TRELLO-new2"), trello.default_mapping())
    # Criado em Doing, foi para QA, voltou (reaberto), QA de novo, Done, arquivado
    assert _statuses(recent.history) == [P, R, P, R, C]
    assert [e.at for e in recent.history] == [_dt(10), _dt(11), _dt(12), _dt(13), _dt(14)]
    assert recent.history[1].actor == "Caio QA"
    assert recent.resolved_at == _dt(11)

    old = normalize(next(t for t in tickets if t.external_key == "TRELLO-old1"), trello.default_mapping())
    assert _statuses(old.history) == [O]


def test_trello_truncated_actions_only_trust_recent_cards(monkeypatch):
    monkeypatch.setattr(trello_module, "ACTION_PAGE", 3)
    monkeypatch.setattr(trello_module, "MAX_ACTION_PAGES", 1)
    trello = get_connector("trello")
    tickets = {t.external_key: t for t in trello.fetch(
        TRELLO_CONFIG, trello.default_mapping(), 10, transport=trello_api([]), history=True)}

    # Ações lidas vão até o dia 13: nenhum dos dois cards é coberto
    assert tickets["TRELLO-new2"].history is None
    assert tickets["TRELLO-old1"].history is None
    # Sem histórico, a resolução ainda é reconstruída do que foi lido
    assert tickets["TRELLO-new2"].resolved_at == _dt(13)


@pytest.fixture
def secret_key(monkeypatch):
    from cryptography.fernet import Fernet

    from app.security import _fernet

    monkeypatch.setenv("CONNECTION_SECRET_KEY", Fernet.generate_key().decode())
    _fernet.cache_clear()
    yield
    _fernet.cache_clear()


def test_saved_connection_reports_partial_history(client, monkeypatch, secret_key):
    # O fake do test_connectors devolve todas as ações de uma vez: com página de 1, o feed fica cortado
    monkeypatch.setattr(trello_module, "ACTION_PAGE", 1)
    monkeypatch.setattr(trello_module, "MAX_ACTION_PAGES", 1)

    conn = client.post(
        "/api/connections",
        json={"name": "QA", "provider": "trello", "config": SAVED_TRELLO_CONFIG},
        headers=API_HEADERS,
    ).json()
    assert client.post(f"/api/connections/{conn['id']}/sync", headers=API_HEADERS).status_code == 202
    last = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).json()["last_sync"]
    assert last["with_history"] == 0
    assert "change history imported for 0" in last["message"]


# ---------------------------------------------------------------- ingest com histórico


def _payload(history=None, status=IssueStatus.OPEN, created=None) -> IssueIngestPayload:
    return IssueIngestPayload(
        external_key="TRELLO-x1", title="Card", severity=Severity.CRITICAL, status=status,
        found_in=FoundIn.PROD, module_name="Checkout", provider=Provider.TRELLO,
        created_at=created or _dt(1), history=history,
    )


def test_tool_history_replaces_rebuilt_transitions_without_churn(client):
    from app.api.ingest import upsert_issue

    history = [StatusEntry(status=O, at=_dt(1)), StatusEntry(status=R, at=_dt(3)),
               StatusEntry(status=P, at=_dt(4)), StatusEntry(status=R, at=_dt(6))]
    with client.session_factory() as session:
        upsert_issue(session, _payload())  # webhook antigo, sem histórico
        upsert_issue(session, _payload(history, status=R))
        issue = session.query(Issue).one()
        transitions = session.query(IssueTransition).filter(IssueTransition.issue_id == issue.id).all()
        ids = {t.id for t in transitions}
        assert sorted((t.transitioned_at.replace(tzinfo=timezone.utc), t.to_status) for t in transitions) == [
            (_dt(1), O), (_dt(3), R), (_dt(4), P), (_dt(6), R)
        ]

        # Mesmo histórico de novo: nada é reescrito
        upsert_issue(session, _payload(history, status=R))
        again = session.query(IssueTransition).filter(IssueTransition.issue_id == issue.id).all()
        assert {t.id for t in again} == ids


# ---------------------------------------------------------------- alertas em import


def test_bulk_import_does_not_page_for_old_tickets(client, monkeypatch):
    monkeypatch.setattr("app.api.connectors.dispatch_slack_alert", lambda alert: False)
    with client.session_factory() as session:
        old = process_ticket(_payload(), session, bulk=True)
        assert old["status"] == "created" and old["alert_triggered"] is False

        fresh = _payload(created=datetime.now(timezone.utc) - timedelta(hours=1))
        fresh.external_key = "TRELLO-x2"
        assert process_ticket(fresh, session, bulk=True)["alert_triggered"] is True

        # Webhook (não é lote) continua alertando mesmo para ticket antigo
        webhook = _payload()
        webhook.external_key = "TRELLO-x3"
        assert process_ticket(webhook, session)["alert_triggered"] is True


# ---------------------------------------------------------------- SSRF


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/rest/api/3/search/jql",
        "http://127.0.0.1:8000/api/ingest/issue",
        "http://[::ffff:127.0.0.1]/",
        "http://[::1]/",
    ],
)
def test_private_and_local_addresses_are_refused(url):
    with pytest.raises(ConnectorError, match="private or local address"):
        check_host(httpx.URL(url))


def test_hostnames_are_checked_after_dns_and_allowlist_opens_internal_servers(monkeypatch):
    monkeypatch.setattr("app.integrations.connectors.base.resolve_host", lambda host: ["192.168.1.20"])
    with pytest.raises(ConnectorError, match="CONNECTOR_ALLOWED_HOSTS"):
        check_host(httpx.URL("https://jira.internal.acme/"))

    monkeypatch.setenv("CONNECTOR_ALLOWED_HOSTS", "jira.internal.acme")
    check_host(httpx.URL("https://jira.internal.acme/"))

    monkeypatch.setenv("CONNECTOR_ALLOWED_HOSTS", "192.168.0.0/16")
    check_host(httpx.URL("https://ado.internal.acme/"))
    with pytest.raises(ConnectorError):
        check_host(httpx.URL("http://10.1.1.1/"))


def test_guard_blocks_requests_and_redirects_before_they_are_sent(client, monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        # Servidor público que redireciona para o endpoint de metadados
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})

    monkeypatch.setattr(
        "app.integrations.connectors.jira.http_client",
        lambda transport=None, **kw: http_client(httpx.MockTransport(handler), **kw),
    )
    config = {"base_url": "http://169.254.169.254", "email": "a@b.co", "api_token": "t", "project_key": "X"}
    res = client.post("/api/connectors/jira/preview", json={"config": config}, headers=API_HEADERS)
    assert res.status_code == 400 and "private or local address" in res.json()["detail"]
    assert seen == []

    config["base_url"] = "https://acme.atlassian.net"
    res = client.post("/api/connectors/jira/preview", json={"config": config}, headers=API_HEADERS)
    assert res.status_code == 400 and "private or local address" in res.json()["detail"]
    assert [r.url.host for r in seen] == ["acme.atlassian.net"]
