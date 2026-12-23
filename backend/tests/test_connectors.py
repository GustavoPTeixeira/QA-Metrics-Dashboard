"""M1 slice 2: contrato de conectores, mapping configurável, Trello e endpoints /api/connectors."""
import json
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.connectors import build_preview
from app.api.deps import get_db
from app.db.base import Base
import app.db.models
from app.db.models import Issue, IssueTransition
from app.domain.enums import FoundIn, IssueStatus, IssueType, Severity
from app.integrations.connectors import CONNECTORS, get_connector, normalize
from app.integrations.connectors.azure_devops import AzureDevOpsConfig
from app.integrations.connectors.base import ConnectorError, RawTicket, TicketLink, http_client
from app.integrations.connectors.jira import JiraConfig
from app.integrations.connectors.mapping import ConnectorMapping, phrase_match
from app.integrations.connectors.trello import TrelloConfig, board_id_from
from app.main import app
from app.domain.enums import Provider

API_HEADERS = {"X-API-Key": "qa-secret-token"}
TRELLO_TOKEN = "trello-secret-token-xyz"


def _ts(day: int, hour: int = 12) -> str:
    return f"2026-11-{day:02d}T{hour:02d}:00:00.000Z"


def _dt(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc)


# IDs do Trello carregam o timestamp de criação nos 8 primeiros dígitos hex
CREATED_NOV_1 = format(int(_dt(1).timestamp()), "08x")


def _card_id(n: int) -> str:
    return f"{CREATED_NOV_1}{n:016x}"


def trello_api(requests_seen: list[httpx.Request] | None = None, fail_status: int | None = None):
    lists = [
        {"id": "L1", "name": "Backlog"},
        {"id": "L2", "name": "Doing"},
        {"id": "L3", "name": "Ready for QA"},
        {"id": "L4", "name": "Done"},
        {"id": "L5", "name": "Blocked"},
    ]
    cards = [
        {  # Fluxo completo até Done
            "id": _card_id(1), "name": "Checkout total off by one cent", "idList": "L4", "closed": False,
            "shortLink": "aaa111", "shortUrl": "https://trello.com/c/aaa111",
            "dateLastActivity": _ts(6), "idMembers": ["m1"],
            "labels": [{"name": "bug"}, {"name": "sev1"}, {"name": "epic:Checkout"}, {"name": "prod"}],
        },
        {  # Lista que o mapping padrão não conhece
            "id": _card_id(2), "name": "Search filter flickers", "idList": "L5", "closed": False,
            "shortLink": "bbb222", "shortUrl": "https://trello.com/c/bbb222",
            "dateLastActivity": _ts(5), "idMembers": [], "labels": [{"name": "", "color": "red"}],
        },
        {  # Arquivado direto do Backlog: não corrigido
            "id": _card_id(3), "name": "Duplicate report", "idList": "L1", "closed": True,
            "shortLink": "ccc333", "shortUrl": "https://trello.com/c/ccc333",
            "dateLastActivity": _ts(4), "idMembers": [], "labels": [{"name": "bug"}],
        },
        {  # Criado direto em Done, sem histórico de movimentação
            "id": _card_id(4), "name": "Typo on login page", "idList": "L4", "closed": False,
            "shortLink": "ddd444", "shortUrl": "https://trello.com/c/ddd444",
            "dateLastActivity": _ts(3), "idMembers": [], "labels": [{"name": "bug"}],
        },
    ]
    actions = [
        {"type": "updateCard", "date": _ts(2), "data": {"card": {"id": _card_id(1)}, "listAfter": {"id": "L2"}}},
        {"type": "updateCard", "date": _ts(3), "data": {"card": {"id": _card_id(1)}, "listAfter": {"id": "L3"}}},
        {"type": "updateCard", "date": _ts(5), "data": {"card": {"id": _card_id(1)}, "listAfter": {"id": "L4"}}},
        {"type": "updateCard", "date": _ts(4), "data": {"card": {"id": _card_id(3), "closed": True}, "old": {"closed": False}}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if requests_seen is not None:
            requests_seen.append(request)
        if fail_status:
            return httpx.Response(fail_status, text="invalid key")
        path = request.url.path
        if path == "/1/boards/AbCd1234":
            return httpx.Response(200, json={"name": "QA Bugs", "url": "https://trello.com/b/AbCd1234"})
        if path.endswith("/lists"):
            return httpx.Response(200, json=lists)
        if path.endswith("/members"):
            return httpx.Response(200, json=[{"id": "m1", "fullName": "Maria QA"}])
        if path.endswith("/cards/all"):
            return httpx.Response(200, json=cards)
        if path.endswith("/actions"):
            return httpx.Response(200, json=actions)
        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


TRELLO_CONFIG = {"board": "https://trello.com/b/AbCd1234/qa-bugs", "api_key": "key123", "token": TRELLO_TOKEN}


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(bind=engine)

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    # O conector do Trello passa a falar com a API falsa
    monkeypatch.setattr(
        "app.integrations.connectors.trello.http_client",
        lambda transport=None, **kw: http_client(trello_api(), **kw),
    )
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        c.session_factory = TestingSessionLocal
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------- mapping


def test_phrase_match_uses_whole_words():
    assert phrase_match("high", "Severity: High")
    assert not phrase_match("high", "highlight")
    assert phrase_match("in progress", "status/in-progress")
    assert not phrase_match("prod", "product-catalog")


def test_mapping_override_merges_and_wins_over_defaults():
    base = get_connector("jira").default_mapping()
    assert base.lookup_status("Done") == IssueStatus.RESOLVED

    team = base.merged({"status_map": {"Done": "Closed", "Pronto p/ QA": "Resolved"}})
    assert team.lookup_status("done") == IssueStatus.CLOSED
    assert team.lookup_status("PRONTO P/ QA") == IssueStatus.RESOLVED
    # O resto do mapping padrão continua valendo
    assert team.lookup_status("In Review") == IssueStatus.IN_PROGRESS


def test_mapping_rejects_unknown_fields_and_bad_sources():
    base = ConnectorMapping()
    with pytest.raises(ValueError):
        base.merged({"colour_map": {}})
    with pytest.raises(ValueError):
        base.merged({"severity_source": "priority"})


# ---------------------------------------------------------------- Jira / GitHub / ADO


def _jira(status: str, category: str | None = None, **fields):
    status_obj = {"name": status}
    if category:
        status_obj["statusCategory"] = {"key": category}
    return {"issue": {"key": "SHOP-1", "fields": {"summary": "x", "status": status_obj, **fields}}}


def test_jira_closed_status_is_closed_not_resolved():
    jira = get_connector("jira")
    mapping = jira.default_mapping()
    assert normalize(jira.parse_webhook(_jira("Closed", "done")), mapping).status == IssueStatus.CLOSED
    assert normalize(jira.parse_webhook(_jira("Done", "done")), mapping).status == IssueStatus.RESOLVED
    # Nome customizado cai na categoria do Jira
    assert normalize(jira.parse_webhook(_jira("Shipped to Prod", "done")), mapping).status == IssueStatus.RESOLVED
    assert normalize(jira.parse_webhook(_jira("Waiting QA", "indeterminate")), mapping).status == IssueStatus.IN_PROGRESS


def test_jira_severity_from_custom_field_is_requested_and_mapped():
    jira = get_connector("jira")
    mapping = jira.default_mapping().merged(
        {"severity_source": "field:customfield_10042", "severity_map": {"sev 1": "Critical"}}
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        issue = _jira("Open", priority={"name": "Low"}, customfield_10042={"value": "Sev 1"})["issue"]
        return httpx.Response(200, json={"issues": [issue]})

    config = JiraConfig(base_url="acme.atlassian.net", email="qa@acme.test", api_token="t", project_key="shop")
    [raw] = jira.fetch(config, mapping, 50, transport=httpx.MockTransport(handler))

    assert "customfield_10042" in seen[0].url.params["fields"]
    assert normalize(raw, mapping).severity == Severity.CRITICAL


@pytest.mark.parametrize(
    ("reason", "message"),
    [("AUTHENTICATED_FAILED", "didn't accept the email and API token"), ("AUTHENTICATION_DENIED", "CAPTCHA")],
)
def test_jira_rejected_login_is_an_error_not_an_empty_project(reason, message):
    # Login recusado: o Jira Cloud responde 200 como visitante anônimo, com a busca vazia
    jira = get_connector("jira")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"issues": [], "isLast": True}, headers={"X-Seraph-LoginReason": reason})

    config = JiraConfig(base_url="acme.atlassian.net", email="qa@acme.test", api_token="wrong", project_key="shop")
    with pytest.raises(ConnectorError, match=message):
        jira.fetch(config, jira.default_mapping(), 50, transport=httpx.MockTransport(handler))


def test_github_closed_as_not_planned_stays_out_of_mttr():
    github = get_connector("github")
    raw = github.parse_webhook(
        {
            "action": "closed",
            "issue": {
                "number": 5, "title": "Old idea", "state": "closed", "state_reason": "not_planned",
                "closed_at": "2026-11-03T10:00:00Z", "labels": [{"name": "bug"}],
            },
        }
    )
    ticket = normalize(raw, github.default_mapping())
    assert ticket.status == IssueStatus.CLOSED
    assert ticket.resolved_at is None


def test_azure_devops_escapes_project_in_wiql_and_url():
    ado = get_connector("azure-devops")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/wiql"):
            return httpx.Response(200, json={"workItems": []})
        return httpx.Response(404)

    config = AzureDevOpsConfig(org_url="https://dev.azure.com/acme/", project="Bob's Store", pat="p")
    assert ado.fetch(config, ado.default_mapping(), 50, transport=httpx.MockTransport(handler)) == []
    wiql = json.loads(seen[0].content)["query"]
    assert "'Bob''s Store'" in wiql
    assert "/Bob%27s%20Store/" in str(seen[0].url)


def test_open_to_closed_jump_records_resolution_for_mttr(client):
    payload = {
        "user": {"displayName": "Bob QA"},
        "issue": {
            "key": "PAY-9",
            "fields": {"summary": "Refund fails", "priority": {"name": "High"}, "status": {"name": "Open"},
                       "created": "2026-11-01T08:00:00.000+0000"},
        },
    }
    client.post("/api/webhooks/jira", json=payload, headers=API_HEADERS)
    payload["issue"]["fields"]["status"] = {"name": "Closed", "statusCategory": {"key": "done"}}
    payload["issue"]["fields"]["resolutiondate"] = "2026-11-01T20:00:00.000+0000"
    client.post("/api/webhooks/jira", json=payload, headers=API_HEADERS)

    with client.session_factory() as session:
        issue = session.query(Issue).filter(Issue.external_key == "PAY-9").one()
        steps = [
            (t.to_status, t.transitioned_at.replace(tzinfo=timezone.utc))
            for t in session.query(IssueTransition)
            .filter(IssueTransition.issue_id == issue.id)
            .order_by(IssueTransition.transitioned_at.asc())
        ]
    assert [s for s, _ in steps] == [IssueStatus.OPEN, IssueStatus.RESOLVED, IssueStatus.CLOSED]
    assert steps[1][1] == datetime(2026, 11, 1, 20, tzinfo=timezone.utc)


# ---------------------------------------------------------------- Trello


def test_trello_board_id_from_url_or_id():
    assert board_id_from("https://trello.com/b/AbCd1234/qa-bugs") == "AbCd1234"
    assert board_id_from(" AbCd1234 ") == "AbCd1234"


def test_trello_fetch_maps_lists_and_rebuilds_resolution_dates():
    trello = get_connector("trello")
    mapping = trello.default_mapping()
    seen: list[httpx.Request] = []
    tickets = trello.fetch(TrelloConfig(**TRELLO_CONFIG), mapping, 50, transport=trello_api(seen))
    by_key = {t.external_key: t for t in tickets}

    # Credenciais vão no header, nunca na URL
    assert all(TRELLO_TOKEN not in str(r.url) for r in seen)
    assert all(TRELLO_TOKEN in r.headers["Authorization"] for r in seen)

    done = normalize(by_key["TRELLO-aaa111"], mapping)
    assert done.status == IssueStatus.CLOSED
    assert done.resolved_at == _dt(3)  # primeira entrada numa lista de "feito" (Ready for QA)
    assert done.closed_at == _dt(5)
    assert done.created_at == _dt(1)
    assert (done.severity, done.issue_type, done.found_in) == (Severity.CRITICAL, IssueType.BUG, FoundIn.PROD)
    assert done.module_name == "Checkout"
    assert done.assignee == "Maria QA"
    assert done.project == "QA Bugs"
    assert done.source_url == "https://trello.com/c/aaa111"

    blocked = normalize(by_key["TRELLO-bbb222"], mapping)
    assert blocked.raw_status == "Blocked"
    assert blocked.status == IssueStatus.OPEN  # lista desconhecida cai no default
    assert blocked.issue_type == IssueType.OTHER

    archived = normalize(by_key["TRELLO-ccc333"], mapping)
    assert archived.status == IssueStatus.CLOSED
    assert archived.resolved_at is None  # nunca passou por "feito": fora do MTTR
    assert archived.closed_at == _dt(4)

    created_done = normalize(by_key["TRELLO-ddd444"], mapping)
    assert created_done.resolved_at == _dt(3)  # fallback: última atividade


def test_trello_max_results_keeps_most_recent_cards():
    trello = get_connector("trello")
    tickets = trello.fetch(TrelloConfig(**TRELLO_CONFIG), trello.default_mapping(), 2, transport=trello_api())
    assert [t.external_key for t in tickets] == ["TRELLO-aaa111", "TRELLO-bbb222"]


# ---------------------------------------------------------------- API


def test_list_connectors_describes_forms_without_secrets(client):
    connectors = {c["provider"]: c for c in client.get("/api/connectors").json()}
    assert set(connectors) == {p.value for p in CONNECTORS}
    trello = connectors["trello"]
    assert trello["config_schema"]["properties"]["token"]["format"] == "password"
    assert trello["default_mapping"]["status_map"]["ready for qa"] == "Resolved"
    assert set(trello["config_schema"]["required"]) == {"board", "api_key", "token"}


def test_preview_reports_unmapped_statuses_and_applies_team_override(client):
    res = client.post(
        "/api/connectors/trello/preview",
        json={"config": TRELLO_CONFIG},
        headers=API_HEADERS,
    )
    assert res.status_code == 200
    preview = res.json()
    assert preview["fetched"] == 4
    assert preview["unmapped_statuses"] == ["Blocked"]
    assert any("Blocked" in w for w in preview["warnings"])
    rows = {r["raw"]: r for r in preview["statuses"]}
    assert rows["Done"] == {"raw": "Done", "mapped": "Closed", "mapped_by": "status", "count": 2}

    res = client.post(
        "/api/connectors/trello/preview",
        json={"config": TRELLO_CONFIG, "mapping": {"status_map": {"Blocked": "In Progress"}}},
        headers=API_HEADERS,
    )
    assert res.json()["unmapped_statuses"] == []

    # Preview não grava nada
    assert client.get("/api/metrics/issues").json() == []


def test_connectors_offer_part_of_the_system_sources_and_preview_counts_tickets_without_one(client):
    connectors = {c["provider"]: c for c in client.get("/api/connectors").json()}
    sources = {provider: [s["value"] for s in c["module_sources"]] for provider, c in connectors.items()}
    assert sources == {
        "jira": ["epic", "field:components", "labels"],
        "azure-devops": ["epic", "field:area", "labels"],
        "github": ["labels", "field:milestone"],
        "trello": ["labels"],
    }
    # O padrão de cada ferramenta é a primeira opção do seletor
    assert all(c["default_mapping"]["module_source"] == sources[p][0] for p, c in connectors.items())

    # Só o primeiro cartão tem label "epic:"; os outros 3 ficam em "No epic"
    preview = client.post("/api/connectors/trello/preview", json={"config": TRELLO_CONFIG}, headers=API_HEADERS).json()
    assert (preview["without_module"], preview["default_module"]) == (3, "No epic")
    assert preview["modules"] == {"No epic": 3, "Checkout": 1}
    assert not any("part of the system" in w for w in preview["warnings"])

    # Prefixo que nenhum cartão usa: todos ficam sem parte do sistema e o preview avisa
    preview = client.post(
        "/api/connectors/trello/preview",
        json={"config": TRELLO_CONFIG, "mapping": {"module_label_prefix": "area:"}},
        headers=API_HEADERS,
    ).json()
    assert preview["without_module"] == 4
    assert any("part of the system" in w for w in preview["warnings"])


def test_connectors_offer_the_repeat_marks_and_preview_counts_them(client):
    connectors = {c["provider"]: c for c in client.get("/api/connectors").json()}
    # Só Jira e Azure DevOps têm links entre tickets: só eles mostram os tipos de link na tela
    assert {p: c["supports_duplicate_links"] for p, c in connectors.items()} == {
        "jira": True, "azure-devops": True, "github": False, "trello": False,
    }
    assert all(c["default_mapping"]["recurring_labels"] == ["recurring"] for c in connectors.values())
    assert connectors["jira"]["default_mapping"]["duplicate_link_types"] == ["Duplicate"]

    preview = client.post("/api/connectors/trello/preview", json={"config": TRELLO_CONFIG}, headers=API_HEADERS).json()
    assert (preview["with_recurring_label"], preview["with_duplicate_link"]) == (0, 0)
    # Um time que marca repetição com outra label confere na prévia quantos tickets ela pega
    preview = client.post(
        "/api/connectors/trello/preview",
        json={"config": TRELLO_CONFIG, "mapping": {"recurring_labels": ["bug"]}},
        headers=API_HEADERS,
    ).json()
    assert preview["with_recurring_label"] == 3

    # Links: só contam os tipos escolhidos
    jira = get_connector("jira")
    raws = [
        RawTicket(provider=Provider.JIRA, external_key=f"SHOP-{n}", title="Bug", links=links)
        for n, links in (
            (1, [TicketLink("Duplicate", "SHOP-9", True)]),
            (2, [TicketLink("Relates", "SHOP-9", True)]),
            (3, None),
        )
    ]
    assert build_preview(jira, raws, jira.default_mapping())["with_duplicate_link"] == 1


def test_sync_imports_trello_tickets_with_lifecycle_and_is_idempotent(client):
    body = {"config": TRELLO_CONFIG, "mapping": {"status_map": {"Blocked": "In Progress"}}}
    first = client.post("/api/connectors/trello/sync", json=body, headers=API_HEADERS).json()
    assert first == {"provider": "trello", "synced_total": 4, "created": 4, "updated": 0, "with_history": 4}

    second = client.post("/api/connectors/trello/sync", json=body, headers=API_HEADERS).json()
    assert (second["created"], second["updated"]) == (0, 4)

    with client.session_factory() as session:
        issue = session.query(Issue).filter(Issue.external_key == "TRELLO-aaa111").one()
        assert issue.provider == Provider.TRELLO.value
        transitions = (
            session.query(IssueTransition)
            .filter(IssueTransition.issue_id == issue.id)
            .order_by(IssueTransition.transitioned_at.asc())
            .all()
        )
        # Histórico real das listas (inclui o Doing), sem transições duplicadas no segundo sync
        assert [t.to_status for t in transitions] == [
            IssueStatus.OPEN, IssueStatus.IN_PROGRESS, IssueStatus.RESOLVED, IssueStatus.CLOSED
        ]
        assert transitions[2].transitioned_at.replace(tzinfo=timezone.utc) == _dt(3)
        blocked = session.query(Issue).filter(Issue.external_key == "TRELLO-bbb222").one()
        assert blocked.status == IssueStatus.IN_PROGRESS

    tickets = {t["external_key"]: t for t in client.get("/api/metrics/issues").json()}
    assert tickets["TRELLO-aaa111"]["provider"] == "Trello"


def test_connector_errors_never_echo_credentials(client, monkeypatch):
    # Config inválida: o erro aponta o campo, sem devolver o valor enviado
    res = client.post(
        "/api/connectors/trello/preview",
        json={"config": {"board": "AbCd1234", "api_key": TRELLO_TOKEN}},
        headers=API_HEADERS,
    )
    assert res.status_code == 422
    assert TRELLO_TOKEN not in res.text
    assert "token" in res.text

    # API da ferramenta recusando a credencial
    monkeypatch.setattr(
        "app.integrations.connectors.trello.http_client",
        lambda transport=None, **kw: http_client(trello_api(fail_status=401), **kw),
    )
    res = client.post("/api/connectors/trello/sync", json={"config": TRELLO_CONFIG}, headers=API_HEADERS)
    assert res.status_code == 400
    assert "Trello returned HTTP 401" in res.json()["detail"]
    assert TRELLO_TOKEN not in res.text


def test_unknown_connector_and_invalid_mapping(client):
    assert client.post("/api/connectors/linear/sync", json={"config": {}}, headers=API_HEADERS).status_code == 404
    res = client.post(
        "/api/connectors/trello/preview",
        json={"config": TRELLO_CONFIG, "mapping": {"status_map": {"Done": "Shipped"}}},
        headers=API_HEADERS,
    )
    assert res.status_code == 422


def test_connector_endpoints_require_api_key(client):
    assert client.post("/api/connectors/trello/preview", json={"config": TRELLO_CONFIG}).status_code == 422
    assert (
        client.post(
            "/api/connectors/trello/sync", json={"config": TRELLO_CONFIG}, headers={"X-API-Key": "wrong"}
        ).status_code
        == 401
    )
