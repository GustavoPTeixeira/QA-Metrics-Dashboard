"""Novo vs recorrente (V1, etapa 2): marcas de repetição que o time põe na ferramenta."""
from datetime import date, datetime, timedelta, timezone

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.api.ingest import upsert_issue
from app.db.base import Base
from app.db.migrate import _alembic_config
from app.db.models import Connection, Issue, IssueTransition, Module
from app.domain.enums import FoundIn, IssueStatus, Provider, Severity
from app.integrations.connectors import get_connector
from app.integrations.connectors.base import RawTicket, TicketLink
from app.integrations.connectors.mapping import ConnectorMapping, normalize
from app.main import app
from app.metrics.recurrence import Period, RecurrenceFilters, recurrence_summary, recurrence_tickets
from test_connector_epics import ADO_CONFIG, ADO_ORG, JIRA_CONFIG, _ado_api, _ado_item, _jira_api, _jira_issue

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _raw(key="SHOP-9", labels=(), links=None):
    """Ticket do Jira como um sync (com links) ou um webhook (links=None) traria."""
    return RawTicket(
        provider=Provider.JIRA,
        external_key=key,
        title=f"Bug {key}",
        raw_status="Open",
        labels=list(labels),
        created_at=NOW,
        links=links,
    )


def test_recurring_label_and_duplicate_links_follow_the_mapping():
    links = [
        TicketLink("Duplicate", "SHOP-1", is_copy=True),
        TicketLink("Relates", "SHOP-2", is_copy=True),
        TicketLink("duplicate", "SHOP-3", is_copy=False),
    ]
    payload = normalize(_raw(labels=["Bug", "Recurring"], links=links), ConnectorMapping())
    assert payload.recurring_label == "Recurring"
    assert [(link.key, link.is_copy) for link in payload.duplicate_links] == [("SHOP-1", True), ("SHOP-3", False)]

    # Cada conexão escolhe a própria label e os tipos de link
    team = ConnectorMapping().merged({"recurring_labels": ["reincidente"], "duplicate_link_types": ["Relates"]})
    payload = normalize(_raw(labels=["Recurring", "reincidente"], links=links), team)
    assert payload.recurring_label == "reincidente"
    assert [link.key for link in payload.duplicate_links] == ["SHOP-2"]

    # Sem label e sem links na resposta da ferramenta
    payload = normalize(_raw(labels=["Bug"]), ConnectorMapping())
    assert (payload.recurring_label, payload.duplicate_links) == (None, None)


def test_links_are_kept_when_the_tool_does_not_send_them(db):
    mapping = ConnectorMapping()
    upsert_issue(db, normalize(_raw(labels=["recurring"], links=[TicketLink("Duplicate", "SHOP-1", True)]), mapping))
    issue = db.query(Issue).filter(Issue.external_key == "SHOP-9").one()
    assert issue.recurring_label == "recurring"
    assert issue.duplicate_links == [{"key": "SHOP-1", "is_copy": True}]

    # Webhook sem os links: ficam os do último sync; a label sai porque o time tirou
    upsert_issue(db, normalize(_raw(), mapping))
    db.refresh(issue)
    assert issue.recurring_label is None
    assert issue.duplicate_links == [{"key": "SHOP-1", "is_copy": True}]

    # A ferramenta mandou a lista vazia: o link foi removido lá
    upsert_issue(db, normalize(_raw(links=[]), mapping))
    db.refresh(issue)
    assert issue.duplicate_links == []


def test_migration_adds_the_marks_and_asks_for_a_full_sync(tmp_path):
    url = f"sqlite:///{(tmp_path / 'qa.db').as_posix()}"
    cfg = _alembic_config(url)
    command.upgrade(cfg, "e6b1c4d8a2f3")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO connections (id, name, provider, config_encrypted, needs_full_sync, "
                "created_at, updated_at) "
                "VALUES ('c1', 'Shop', 'jira', 'x', 0, '2026-12-17 12:00:00', '2026-12-17 12:00:00')"
            ))
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            # Os tickets já gravados não têm as marcas: o próximo sync traz tudo
            assert conn.execute(text("SELECT needs_full_sync FROM connections WHERE id = 'c1'")).scalar_one()
        columns = {c["name"] for c in inspect(engine).get_columns("issues")}
        assert {"recurring_label", "duplicate_links"} <= columns
    finally:
        engine.dispose()


def test_migration_asks_for_a_full_sync_to_mark_the_epics(tmp_path):
    url = f"sqlite:///{(tmp_path / 'qa.db').as_posix()}"
    cfg = _alembic_config(url)
    command.upgrade(cfg, "f3a8c2e5b9d1")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO connections (id, name, provider, config_encrypted, needs_full_sync, "
                "created_at, updated_at) "
                "VALUES ('c1', 'Shop', 'jira', 'x', 0, '2026-12-24 12:00:00', '2026-12-24 12:00:00')"
            ))
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            # Os épicos já gravados estão como Story: o próximo sync grava o tipo Epic
            assert conn.execute(text("SELECT needs_full_sync FROM connections WHERE id = 'c1'")).scalar_one()
    finally:
        engine.dispose()


def _jira_link(other, side, name="Duplicate"):
    return {
        "type": {"name": name, "inward": f"is {name.lower()}d by", "outward": f"{name.lower()}s"},
        side: {"key": other},
    }


def test_jira_sync_brings_the_links_with_their_direction():
    jira = get_connector("jira")
    issue = _jira_issue("SHOP-30")
    issue["fields"]["issuelinks"] = [
        _jira_link("SHOP-12", "outwardIssue"),  # SHOP-30 duplicates SHOP-12: é a cópia
        _jira_link("SHOP-31", "inwardIssue"),  # SHOP-31 duplicates SHOP-30
        _jira_link("SHOP-5", "outwardIssue", name="Relates"),
    ]
    seen: list = []
    [ticket] = jira.fetch(JIRA_CONFIG, jira.default_mapping(), 50, transport=_jira_api([issue], [], seen))

    assert "issuelinks" in seen[0].url.params["fields"].split(",")
    assert [(link.link_type, link.other_key, link.is_copy) for link in ticket.links] == [
        ("Duplicate", "SHOP-12", True),
        ("Duplicate", "SHOP-31", False),
        ("Relates", "SHOP-5", True),
    ]
    payload = normalize(ticket, jira.default_mapping())
    assert [(link.key, link.is_copy) for link in payload.duplicate_links] == [("SHOP-12", True), ("SHOP-31", False)]

    # Webhook sem o campo: None mantém os links gravados
    assert jira.parse_webhook({"issue": _jira_issue("SHOP-30")}).links is None


def _ado_relation(rel, other_id):
    return {"rel": rel, "url": f"{ADO_ORG}/_apis/wit/workItems/{other_id}", "attributes": {"isLocked": False}}


def test_azure_devops_sync_brings_the_links_with_their_direction():
    ado = get_connector("azure-devops")
    copy, original = _ado_item(31), _ado_item(12)
    copy["relations"] = [
        _ado_relation("System.LinkTypes.Duplicate-Reverse", 12),  # "Duplicate Of": o 31 é a cópia
        _ado_relation("System.LinkTypes.Related", 5),
        {"rel": "ArtifactLink", "url": "vstfs:///Git/Commit/abc", "attributes": {"name": "Fixed in Commit"}},
    ]
    original["relations"] = [_ado_relation("System.LinkTypes.Duplicate-Forward", 31)]
    seen: list = []
    tickets = ado.fetch(ADO_CONFIG, ado.default_mapping(), 50, transport=_ado_api([copy, original, _ado_item(7)], [], seen))

    links = {t.external_key: [(link.link_type, link.other_key, link.is_copy) for link in t.links] for t in tickets}
    assert links == {
        "ADO-31": [("Duplicate", "ADO-12", True), ("Related", "ADO-5", False)],
        "ADO-12": [("Duplicate", "ADO-31", False)],
        # O sync pediu as relações: sem nenhuma, a lista vazia apaga os links gravados
        "ADO-7": [],
    }
    [batch] = [r for r in seen if r.url.path == "/acme/Shop/_apis/wit/workitems"]
    assert batch.url.params["$expand"] == "All"
    payload = normalize(tickets[0], ado.default_mapping())
    assert [(link.key, link.is_copy) for link in payload.duplicate_links] == [("ADO-12", True)]

    # Webhook de update sem as relações: None mantém os links gravados
    update = {"eventType": "workitem.updated", "resource": {"workItemId": 31, "revision": _ado_item(31)}}
    assert ado.parse_webhook(update).links is None


# ---------------------------------------------------------------- novo vs recorrente

# Terça 1 a segunda 14 de dezembro: 3 semanas, a primeira e a última incompletas
PERIOD = Period(date(2026, 12, 1), date(2026, 12, 14))
OPEN, DOING, RESOLVED, CLOSED = IssueStatus.OPEN, IssueStatus.IN_PROGRESS, IssueStatus.RESOLVED, IssueStatus.CLOSED
CHECKOUT_URL = "https://shop.atlassian.net/browse/SHOP-100"


def _at(month, day, hour=10, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=timezone.utc)


def _copy_of(key):
    return [{"key": key, "is_copy": True}]


def _seed(session):
    """Conjunto de referência: cada ticket cobre uma regra combinada (docs/BACKLOG.md, seção 0.1)."""
    session.add_all([
        Connection(id="conn-shop", name="Shop team", provider="jira", config_encrypted="x"),
        Connection(id="conn-pay", name="Payments team", provider="trello", config_encrypted="x"),
        Module(id="checkout", name="Checkout", owner_team="SHOP", connection_id="conn-shop", source="epic",
               external_key="SHOP-100", source_url=CHECKOUT_URL),
        Module(id="search", name="Search", owner_team="SHOP", connection_id="conn-shop", source="epic",
               external_key="SHOP-200"),
        Module(id="no-epic", name="No epic", owner_team="SHOP", connection_id="conn-shop", source="epic"),
        Module(id="payments", name="Payments", owner_team="PAY", connection_id="conn-pay", source="labels"),
    ])

    def ticket(key, created, module, steps=(), *, conn="conn-shop", kind="Bug", label=None, links=None,
               removed=False):
        """`steps`: (status, quando) depois da criação, que sempre começa em Open."""
        issue = Issue(
            external_key=key, title=f"Bug {key}", severity=Severity.MEDIUM,
            status=steps[-1][0] if steps else OPEN, found_in=FoundIn.PR, module_id=module, created_at=created,
            provider="trello" if conn == "conn-pay" else "jira", issue_type=kind, connection_id=conn,
            source_url=f"https://tool.test/{key}", recurring_label=label, duplicate_links=links,
            removed_at_source_at=_at(12, 12) if removed else None,
        )
        session.add(issue)
        session.flush()
        previous = None
        for status, at in ((OPEN, created), *steps):
            session.add(IssueTransition(
                issue_id=issue.id, from_status=previous, to_status=status, transitioned_at=at, actor="qa"
            ))
            previous = status

    # Novos
    ticket("SHOP-1", _at(12, 2), "checkout")
    ticket("SHOP-24", _at(12, 10), "no-epic", links=[{"key": "SHOP-998", "is_copy": False}])  # o outro é a cópia
    ticket("PAY-1", _at(12, 14, 23, 30), "payments", conn="conn-pay")
    # Reabertos
    ticket("SHOP-2", _at(11, 10), "checkout", [(RESOLVED, _at(11, 20)), (OPEN, _at(12, 3))])
    # Criado e reaberto no período: conta só como recorrente
    ticket("SHOP-3", _at(12, 2, 11), "search", [(RESOLVED, _at(12, 4)), (DOING, _at(12, 8, 8))])
    ticket("SHOP-4", _at(11, 1), "checkout", [
        (RESOLVED, _at(11, 5)), (OPEN, _at(12, 2)), (RESOLVED, _at(12, 3)), (OPEN, _at(12, 9, 9)),
    ])
    # Repetidos
    ticket("SHOP-10", _at(10, 1), "checkout", [(RESOLVED, _at(10, 5)), (CLOSED, _at(10, 6))])  # original corrigido
    ticket("SHOP-11", _at(12, 5), "checkout", links=_copy_of("SHOP-10"))
    ticket("SHOP-12", _at(12, 7), "search", links=[{"key": "SHOP-10", "is_copy": False}])  # link no sentido errado
    ticket("SHOP-20", _at(11, 25), "search")  # original ainda aberto
    ticket("SHOP-21", _at(12, 8, 11), "search", links=_copy_of("SHOP-20"))  # duplicata de bug aberto
    ticket("SHOP-22", _at(12, 8, 12), "no-epic", label="recurring", links=_copy_of("SHOP-20"))  # a label vale
    ticket("SHOP-23", _at(12, 9, 15), "no-epic", links=_copy_of("SHOP-999"))  # original fora do dashboard
    # Fora das contas
    ticket("SHOP-30", _at(12, 3), "checkout", removed=True)
    ticket("SHOP-31", _at(12, 3), "checkout", kind="Story")
    ticket("SHOP-100", _at(12, 2), "checkout", kind="Epic")  # o próprio épico Checkout (D10)
    ticket("SHOP-32", _at(12, 15), "no-epic")  # depois do período
    ticket("SHOP-33", _at(10, 1), "checkout", [(RESOLVED, _at(10, 2)), (OPEN, _at(11, 28))])  # reaberto antes
    session.commit()


@pytest.fixture
def seeded():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions() as session:
        _seed(session)
    yield sessions
    engine.dispose()


def test_totals_follow_the_agreed_rules(seeded):
    with seeded() as db:
        totals = recurrence_summary(db, PERIOD, RecurrenceFilters())["totals"]
    assert totals == {"new": 3, "recurring": 7, "reopened": 3, "repeated": 4, "duplicate_reports": 1, "open": 14}


def test_weekly_trend_applies_the_rule_to_each_week(seeded):
    with seeded() as db:
        weeks = recurrence_summary(db, PERIOD, RecurrenceFilters())["weeks"]
    # SHOP-3 é novo na semana em que foi criado e recorrente na semana em que voltou
    assert weeks == [
        {"start": "2026-11-30", "new": 2, "recurring": 3},
        {"start": "2026-12-07", "new": 1, "recurring": 5},
        {"start": "2026-12-14", "new": 1, "recurring": 0},
    ]


def test_epics_with_the_most_problems_come_first(seeded):
    with seeded() as db:
        modules = recurrence_summary(db, PERIOD, RecurrenceFilters())["modules"]
    assert [(m["name"], m["new"], m["recurring"], m["open"]) for m in modules] == [
        ("Checkout", 1, 3, 5),
        ("No epic", 1, 2, 4),
        ("Search", 0, 2, 4),
        ("Payments", 1, 0, 1),
    ]
    assert modules[0]["url"] == CHECKOUT_URL
    # Time de cada parte do sistema: o nome da conexão, para separar epics com o mesmo nome
    assert [m["team"] for m in modules] == ["Shop team", "Shop team", "Shop team", "Payments team"]

    # Sem conexão (ingestão manual): o time gravado na parte do sistema
    with seeded() as db:
        db.get(Module, "payments").connection_id = None
        modules = recurrence_summary(db, PERIOD, RecurrenceFilters())["modules"]
    assert modules[-1]["team"] == "PAY"


def test_lists_say_why_each_ticket_is_there(seeded):
    everything = RecurrenceFilters()
    with seeded() as db:
        recurring = recurrence_tickets(db, PERIOD, everything, "recurring", limit=50, offset=0)
        new = recurrence_tickets(db, PERIOD, everything, "new", limit=50, offset=0)
        duplicates = recurrence_tickets(db, PERIOD, everything, "duplicate", limit=50, offset=0)
        page = recurrence_tickets(db, PERIOD, everything, "recurring", limit=2, offset=2)

    rows = {r["key"]: r for r in recurring["items"]}
    assert list(rows) == ["SHOP-23", "SHOP-4", "SHOP-22", "SHOP-3", "SHOP-12", "SHOP-11", "SHOP-2"]
    assert (rows["SHOP-4"]["reasons"], rows["SHOP-4"]["reopen_count"]) == (["reopened"], 2)
    assert rows["SHOP-4"]["last_reopened_at"] == "2026-12-09T09:00:00+00:00"
    assert rows["SHOP-11"]["original"] == {"key": "SHOP-10", "url": "https://tool.test/SHOP-10"}
    assert rows["SHOP-12"]["original"]["key"] == "SHOP-10"
    assert (rows["SHOP-22"]["reasons"], rows["SHOP-22"]["label"]) == (["repeated"], "recurring")
    assert rows["SHOP-23"]["original"] == {"key": "SHOP-999", "url": None}
    assert rows["SHOP-11"]["module"] == {"id": "checkout", "name": "Checkout", "url": CHECKOUT_URL}
    assert (rows["SHOP-11"]["connection"], rows["SHOP-11"]["provider"]) == ("Shop team", "Jira")

    assert [r["key"] for r in new["items"]] == ["PAY-1", "SHOP-24", "SHOP-1"]
    [duplicate] = duplicates["items"]
    assert (duplicate["key"], duplicate["original"]["key"]) == ("SHOP-21", "SHOP-20")
    assert (page["total"], [r["key"] for r in page["items"]]) == (7, ["SHOP-22", "SHOP-3"])


def test_filters_by_connection_epic_and_type(seeded):
    with seeded() as db:
        payments = recurrence_summary(db, PERIOD, RecurrenceFilters(connection_ids=("conn-pay",)))
        search = recurrence_summary(db, PERIOD, RecurrenceFilters(module_id="search"))
        all_types = recurrence_summary(db, PERIOD, RecurrenceFilters(issue_type=None))

    assert [payments["totals"][k] for k in ("new", "recurring", "open")] == [1, 0, 1]
    assert [m["name"] for m in payments["modules"]] == ["Payments"]
    # O original de SHOP-12 está em outro épico: SHOP-12 continua repetido
    assert [search["totals"][k] for k in ("new", "recurring", "duplicate_reports", "open")] == [0, 2, 1, 4]
    # Todos os tipos: a story SHOP-31 entra como nova; o épico SHOP-100 não conta, mas agrupa os tickets dele
    assert [all_types["totals"][k] for k in ("new", "open")] == [4, 15]
    checkout = next(m for m in all_types["modules"] if m["name"] == "Checkout")
    assert [checkout[k] for k in ("new", "recurring", "open")] == [2, 3, 6]


@pytest.fixture
def api(seeded):
    def override_get_db():
        with seeded() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_api_reads_the_period_and_the_filters(api):
    period = {"from": "2026-12-01", "to": "2026-12-14"}
    body = api.get("/api/metrics/recurrence", params=period).json()
    assert (body["from"], body["to"], body["type"]) == ("2026-12-01", "2026-12-14", "Bug")
    assert [body["totals"]["new"], body["totals"]["recurring"], len(body["weeks"])] == [3, 7, 3]

    params = {**period, "kind": "new", "connection_id": ["conn-pay", "conn-shop"], "type": "ALL", "limit": 2}
    page = api.get("/api/metrics/recurrence/tickets", params=params).json()
    assert (page["total"], [r["key"] for r in page["items"]]) == (4, ["PAY-1", "SHOP-24"])

    # Sem período: os últimos 30 dias até hoje
    body = api.get("/api/metrics/recurrence").json()
    assert date.fromisoformat(body["to"]) - date.fromisoformat(body["from"]) == timedelta(days=29)

    invalid = [
        ("/api/metrics/recurrence", {"from": "2026-12-14", "to": "2026-12-01"}),
        ("/api/metrics/recurrence", {"from": "2025-12-01", "to": "2026-12-14"}),
        ("/api/metrics/recurrence", {**period, "type": "Epic"}),
        ("/api/metrics/recurrence/tickets", {**period, "kind": "old"}),
        ("/api/metrics/recurrence/tickets", period),
    ]
    for url, params in invalid:
        assert api.get(url, params=params).status_code == 422, (url, params)
