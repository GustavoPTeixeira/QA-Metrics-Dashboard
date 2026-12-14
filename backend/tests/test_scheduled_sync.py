"""M2 slice 3: sync automático incremental, sync completo diário e tickets removidos na ferramenta."""
import json
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.connections import (
    FULL_SYNC_EVERY,
    INCREMENTAL_OVERLAP,
    plan_sync,
    run_sync,
)
from app.api.connectors import SYNC_MAX_TICKETS
from app.api.sync_scheduler import SyncScheduler, start_due_syncs
from app.db.base import Base
from app.db.models import Connection, Issue, utcnow
from app.domain.enums import Provider
from app.integrations.connectors import get_connector
from app.integrations.connectors.base import RawTicket
from app.integrations.connectors.jira import with_updated_since
from app.metrics.defects import count_open_s1_production_defects
from app.security import _fernet, encrypt_json

from test_background_and_webhooks import _enable, _github_issue_event, _post_github, _sign
from test_connectors import API_HEADERS, TRELLO_CONFIG, client  # noqa: F401
from test_sync_history import (
    ADO_CONFIG,
    GITHUB_CONFIG,
    JIRA_CONFIG,
    TRELLO_CONFIG as TRELLO_TEST_CONFIG,
    ado_api,
    github_api,
    jira_api,
    trello_api,
)

SINCE = datetime(2026, 11, 20, 8, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setenv("CONNECTION_SECRET_KEY", Fernet.generate_key().decode())
    _fernet.cache_clear()
    monkeypatch.setattr("app.api.connectors.dispatch_slack_alert", lambda alert: False)
    yield
    _fernet.cache_clear()


# ---------------------------------------------------------------- busca incremental em cada ferramenta


@pytest.mark.parametrize(
    "jql, expected_prefix, expected_suffix",
    [
        ("project = SHOP", "(project = SHOP) AND updated >= ", ""),
        ("project = SHOP ORDER BY created DESC", "(project = SHOP) AND updated >= ", " ORDER BY created DESC"),
        ("order by updated", "updated >= ", " order by updated"),
    ],
)
def test_jira_incremental_clause_keeps_the_order_by_at_the_end(jql, expected_prefix, expected_suffix):
    result = with_updated_since(jql, utcnow() - timedelta(minutes=44, seconds=10))
    assert result == f'{expected_prefix}"-45m"{expected_suffix}'


def test_jira_incremental_fetch_sends_the_clause():
    jira = get_connector("jira")
    seen: list[httpx.Request] = []
    jira.fetch(JIRA_CONFIG, jira.default_mapping(), 10, transport=jira_api(seen), updated_since=SINCE)

    jql = seen[0].url.params["jql"]
    assert jql.startswith('(project = "SHOP") AND updated >= "-') and jql.endswith("m\" ORDER BY created DESC")


def test_github_incremental_fetch_uses_since():
    github = get_connector("github")
    seen: list[httpx.Request] = []
    github.fetch(GITHUB_CONFIG, github.default_mapping(), 50, transport=github_api(seen, []), updated_since=SINCE)
    assert seen[0].url.params["since"] == "2026-11-20T08:30:00Z"

    seen.clear()
    github.fetch(GITHUB_CONFIG, github.default_mapping(), 50, transport=github_api(seen, []))
    assert "since" not in seen[0].url.params


def test_azure_devops_incremental_fetch_filters_changed_date_with_time():
    ado = get_connector("azure-devops")
    seen: list[httpx.Request] = []
    ado.fetch(ADO_CONFIG, ado.default_mapping(), 10, transport=ado_api(seen), updated_since=SINCE)

    wiql = next(r for r in seen if r.url.path.endswith("/wiql"))
    assert "[System.ChangedDate] >= '2026-11-20T08:30:00Z'" in json.loads(wiql.content)["query"]
    assert wiql.url.params["timePrecision"] == "true"


def test_trello_incremental_fetch_keeps_only_recently_active_cards():
    trello = get_connector("trello")
    seen: list[httpx.Request] = []
    tickets = trello.fetch(
        TRELLO_TEST_CONFIG, trello.default_mapping(), 10, transport=trello_api(seen), updated_since=SINCE
    )
    # Última atividade dos dois cards (02/11 e 16/11) antes do corte de 20/11
    assert tickets == []

    tickets = trello.fetch(
        TRELLO_TEST_CONFIG, trello.default_mapping(), 10, transport=trello_api(seen),
        updated_since=datetime(2026, 11, 10, tzinfo=timezone.utc),
    )
    assert [t.external_key for t in tickets] == ["TRELLO-new2"]


# ---------------------------------------------------------------- completo ou incremental


def _conn(**fields) -> Connection:
    return Connection(name="x", provider="trello", config_encrypted="", **fields)


def test_plan_sync_runs_full_first_after_changes_daily_and_on_request():
    now = utcnow()
    recent = now - timedelta(minutes=30)

    assert plan_sync(_conn(), now) is None  # primeiro sync
    assert plan_sync(_conn(sync_cursor_at=recent, last_full_sync_at=None), now) is None
    assert plan_sync(_conn(sync_cursor_at=recent, last_full_sync_at=recent, needs_full_sync=True), now) is None
    assert plan_sync(_conn(sync_cursor_at=recent, last_full_sync_at=now - FULL_SYNC_EVERY), now) is None
    assert plan_sync(_conn(sync_cursor_at=recent, last_full_sync_at=recent), now, force_full=True) is None

    incremental = _conn(sync_cursor_at=recent, last_full_sync_at=now - timedelta(hours=3), needs_full_sync=False)
    assert plan_sync(incremental, now) == recent - INCREMENTAL_OVERLAP
    # SQLite devolve sem fuso: continua comparável
    naive = _conn(sync_cursor_at=recent.replace(tzinfo=None), last_full_sync_at=recent.replace(tzinfo=None))
    assert plan_sync(naive, now) == recent - INCREMENTAL_OVERLAP


# ---------------------------------------------------------------- sync pela API, com a ferramenta falsa


def _ticket(key: str, status: str = "Backlog") -> RawTicket:
    return RawTicket(
        provider=Provider.TRELLO,
        external_key=f"TRELLO-{key}",
        title=f"Card {key}",
        raw_status=status,
        labels=["bug", "sev1", "prod"],
        created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    )


class FakeTool:
    """Substitui a busca na ferramenta: devolve `tickets` e guarda como foi chamada."""

    def __init__(self, tickets: list[RawTicket]):
        self.tickets = tickets
        self.calls: list[dict] = []

    def __call__(self, connector, config, mapping, max_results, history=False, updated_since=None):
        self.calls.append({"history": history, "updated_since": updated_since, "max_results": max_results})
        return self.tickets[:max_results]


@pytest.fixture
def tool(monkeypatch):
    fake = FakeTool([_ticket("a1"), _ticket("b2"), _ticket("c3")])
    monkeypatch.setattr("app.api.connections.fetch_tickets", fake)
    return fake


def _create(client, **overrides):
    body = {"name": "QA board", "provider": "trello", "config": TRELLO_CONFIG, **overrides}
    res = client.post("/api/connections", json=body, headers=API_HEADERS)
    assert res.status_code == 201, res.text
    return res.json()


def _sync(client, connection_id, **body):
    res = client.post(f"/api/connections/{connection_id}/sync", json=body or None, headers=API_HEADERS)
    assert res.status_code == 202 and res.json()["started"] is True, res.text
    return client.get(f"/api/connections/{connection_id}", headers=API_HEADERS).json()


def _db_conn(client, connection_id) -> Connection:
    with client.session_factory() as session:
        conn = session.get(Connection, connection_id)
        session.expunge(conn)
        return conn


def _removed_keys(client) -> set[str]:
    with client.session_factory() as session:
        return {i.external_key for i in session.query(Issue).filter(Issue.removed_at_source_at.isnot(None))}


def test_first_sync_is_full_and_the_next_one_only_fetches_changes(client, tool):
    conn = _create(client)

    after = _sync(client, conn["id"])
    assert after["last_sync"]["kind"] == "full" and after["last_sync"]["removed"] == 0
    assert tool.calls[-1]["updated_since"] is None and tool.calls[-1]["history"] is True
    cursor = _db_conn(client, conn["id"]).sync_cursor_at
    assert cursor is not None

    tool.tickets = [_ticket("b2", status="Doing")]
    after = _sync(client, conn["id"])
    last = after["last_sync"]
    assert last["kind"] == "incremental" and last["total"] == 1 and last["message"] == "Synced 1 changed tickets"
    # Desde o início do sync anterior, com folga; Trello não busca histórico no incremental
    assert tool.calls[-1]["updated_since"] == cursor.replace(tzinfo=timezone.utc) - INCREMENTAL_OVERLAP
    assert tool.calls[-1]["history"] is False
    assert _db_conn(client, conn["id"]).sync_cursor_at > cursor

    tool.tickets = []
    assert _sync(client, conn["id"])["last_sync"]["message"] == "No changes since the last sync"


def test_full_sync_marks_missing_tickets_removed_and_brings_them_back(client, tool):
    conn = _create(client)
    _sync(client, conn["id"])
    with client.session_factory() as session:
        assert count_open_s1_production_defects(session) == 3

    # Apagado na ferramenta: o incremental não tem como saber
    tool.tickets = [_ticket("a1"), _ticket("c3")]
    assert _sync(client, conn["id"])["last_sync"]["kind"] == "incremental"
    assert _removed_keys(client) == set()

    after = _sync(client, conn["id"], full=True)
    assert after["last_sync"]["kind"] == "full" and after["last_sync"]["removed"] == 1
    assert "1 no longer in Trello" in after["last_sync"]["message"]
    assert after["removed_count"] == 1 and after["ticket_count"] == 3
    assert _removed_keys(client) == {"TRELLO-b2"}

    # Continua no board, marcado; sai das métricas
    board = {t["external_key"]: t for t in client.get("/api/metrics/issues").json()}
    assert board["TRELLO-b2"]["removed_at_source"] is True and board["TRELLO-a1"]["removed_at_source"] is False
    with client.session_factory() as session:
        assert count_open_s1_production_defects(session) == 2

    # Voltou para o filtro (ou foi restaurado): o próximo sync tira a marca
    tool.tickets = [_ticket("a1"), _ticket("b2"), _ticket("c3")]
    after = _sync(client, conn["id"], full=True)
    assert after["removed_count"] == 0 and _removed_keys(client) == set()


def test_removals_are_not_marked_when_the_sync_hit_the_limit_or_came_back_empty(client, tool):
    conn = _create(client)
    _sync(client, conn["id"])

    # No limite: o que não veio pode só ter ficado de fora
    tool.tickets = [_ticket("a1"), _ticket("b2")]
    after = _sync(client, conn["id"], full=True, max_results=2)
    assert after["last_sync"]["removed"] is None and "removals weren't checked" in after["last_sync"]["message"]

    # Nada veio: mais provável filtro errado ou falha da ferramenta do que tudo apagado
    tool.tickets = []
    after = _sync(client, conn["id"], full=True)
    assert after["last_sync"]["removed"] is None and "Check the connection's filter" in after["last_sync"]["message"]
    assert _removed_keys(client) == set()


def test_incremental_sync_at_the_limit_schedules_a_full_one(client, tool):
    conn = _create(client)
    _sync(client, conn["id"])
    cursor = _db_conn(client, conn["id"]).sync_cursor_at

    after = _sync(client, conn["id"], max_results=2)
    assert after["last_sync"]["kind"] == "incremental" and "next sync will be a full one" in after["last_sync"]["message"]
    assert after["needs_full_sync"] is True
    assert _db_conn(client, conn["id"]).sync_cursor_at == cursor
    assert _sync(client, conn["id"])["last_sync"]["kind"] == "full"


def test_changing_mapping_or_filter_makes_the_next_sync_full(client, tool):
    conn = _create(client)
    url = f"/api/connections/{conn['id']}"
    _sync(client, conn["id"])

    # Só o intervalo, ou o mesmo mapping: nada a reprocessar
    res = client.patch(url, json={"sync_interval_minutes": 60, "mapping": {}}, headers=API_HEADERS)
    assert res.json()["needs_full_sync"] is False and res.json()["schedule"]["interval_minutes"] == 60
    # Credencial em branco mantém a salva: config igual
    res = client.patch(url, json={"config": {"token": ""}}, headers=API_HEADERS)
    assert res.json()["needs_full_sync"] is False

    res = client.patch(url, json={"mapping": {"status_map": {"Blocked": "In Progress"}}}, headers=API_HEADERS)
    assert res.json()["needs_full_sync"] is True
    after = _sync(client, conn["id"])
    assert after["last_sync"]["kind"] == "full" and after["needs_full_sync"] is False

    res = client.patch(url, json={"config": {"board": "https://trello.com/b/Other999"}}, headers=API_HEADERS)
    assert res.json()["needs_full_sync"] is True


def test_daily_full_sync(client, tool):
    conn = _create(client)
    _sync(client, conn["id"])
    with client.session_factory() as session:
        session.get(Connection, conn["id"]).last_full_sync_at = utcnow() - FULL_SYNC_EVERY - timedelta(minutes=1)
        session.commit()
    assert _sync(client, conn["id"])["last_sync"]["kind"] == "full"
    assert _sync(client, conn["id"])["last_sync"]["kind"] == "incremental"


# ---------------------------------------------------------------- agendamento


def test_interval_is_validated_and_reported_with_the_next_run(client, monkeypatch):
    for bad in (3, 2000, -1):
        body = {"name": "x", "provider": "trello", "config": TRELLO_CONFIG, "sync_interval_minutes": bad}
        assert client.post("/api/connections", json=body, headers=API_HEADERS).status_code == 422

    conn = _create(client)
    assert conn["schedule"]["interval_minutes"] == 30
    # Os testes rodam com SYNC_SCHEDULER=0: a tela avisa que não há sync automático neste servidor
    assert conn["schedule"]["scheduler_enabled"] is False and conn["schedule"]["next_run_at"] is None

    monkeypatch.setenv("SYNC_SCHEDULER", "1")
    got = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).json()
    created = datetime.fromisoformat(got["created_at"])
    assert datetime.fromisoformat(got["schedule"]["next_run_at"]) == created + timedelta(minutes=30)

    off = client.patch(f"/api/connections/{conn['id']}", json={"sync_interval_minutes": 0}, headers=API_HEADERS)
    assert off.json()["schedule"] == {"interval_minutes": 0, "scheduler_enabled": True, "next_run_at": None}


def test_scheduler_starts_only_due_connections_once(client, tool):
    due = _create(client, name="due")
    not_yet = _create(client, name="recent")
    off = _create(client, name="off", sync_interval_minutes=0)
    running = _create(client, name="running")
    broken = _create(client, name="broken key")

    now = utcnow()
    with client.session_factory() as session:
        for conn_id in (due["id"], running["id"], broken["id"]):
            session.get(Connection, conn_id).last_sync_at = now - timedelta(minutes=31)
        session.get(Connection, not_yet["id"]).last_sync_at = now - timedelta(minutes=10)
        session.get(Connection, off["id"]).last_sync_at = now - timedelta(days=3)
        session.get(Connection, running["id"]).sync_started_at = now - timedelta(minutes=1)
        session.get(Connection, broken["id"]).config_encrypted = "not-readable"
        session.commit()

    submitted = []
    started = start_due_syncs(client.session_factory, now, lambda *args: submitted.append(args))
    assert started == [due["id"]]
    assert submitted == [(run_sync, client.session_factory, due["id"], SYNC_MAX_TICKETS)]
    assert _db_conn(client, due["id"]).sync_started_at is not None

    # Já marcado como rodando: o próximo tique não começa de novo
    assert start_due_syncs(client.session_factory, now + timedelta(minutes=1), lambda *args: None) == []

    # O sync roda no pool e libera a conexão; só volta a vencer depois do intervalo
    run_sync(*submitted[0][1:])
    assert _db_conn(client, due["id"]).last_sync_status == "ok"
    assert start_due_syncs(client.session_factory, utcnow(), lambda *args: None) == []
    later = start_due_syncs(client.session_factory, utcnow() + timedelta(minutes=31), lambda *args: None)
    assert set(later) == {due["id"], not_yet["id"]}


def test_scheduler_thread_runs_due_syncs_in_its_pool(tmp_path, tool):
    # Banco em arquivo: a thread do agendador e a do pool abrem conexões próprias
    engine = create_engine(f"sqlite:///{tmp_path / 'scheduler.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as session:
        conn = Connection(
            name="board", provider="trello", config_encrypted=encrypt_json(TRELLO_CONFIG),
            sync_interval_minutes=5, created_at=utcnow() - timedelta(hours=1),
        )
        session.add(conn)
        session.commit()
        connection_id = conn.id

    scheduler = SyncScheduler(factory, tick_seconds=0.05)
    scheduler.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with factory() as session:
                if session.get(Connection, connection_id).last_sync_status:
                    break
            time.sleep(0.05)
    finally:
        scheduler.stop()

    with factory() as session:
        synced = session.get(Connection, connection_id)
        assert (synced.last_sync_status, synced.last_sync_kind, synced.last_sync_total) == ("ok", "full", 3)
        assert synced.sync_started_at is None
    engine.dispose()


# ---------------------------------------------------------------- webhooks de exclusão


def test_github_deleted_issue_is_marked_removed_and_reappears_when_recreated(client):
    from test_background_and_webhooks import GITHUB_CONFIG as SAVED_GITHUB_CONFIG

    conn = _create(client, provider="github", config=SAVED_GITHUB_CONFIG)
    secret = _enable(client, conn["id"])["secret"]

    assert _post_github(client, conn["id"], secret, _github_issue_event()).json()["status"] == "created"
    res = _post_github(client, conn["id"], secret, _github_issue_event(action="deleted"))
    assert res.json() == {"status": "removed", "external_key": "GH-shop-42"}
    assert _removed_keys(client) == {"GH-shop-42"}

    # Exclusão de ticket que nunca foi importado: nada a fazer
    other = _github_issue_event(action="deleted")
    other["issue"]["number"] = 7
    assert _post_github(client, conn["id"], secret, other).json() == {"status": "ignore"}

    assert _post_github(client, conn["id"], secret, _github_issue_event(action="edited")).json()["status"] == "updated"
    assert _removed_keys(client) == set()


def test_jira_and_azure_devops_delete_events(client):
    jira_config = {"base_url": "https://acme.atlassian.net", "email": "qa@acme.io", "api_token": "t", "project_key": "SHOP"}
    jira_conn = _create(client, provider="jira", config=jira_config)
    jira_secret = _enable(client, jira_conn["id"])["secret"]

    def post_jira(payload):
        body = json.dumps(payload).encode()
        return client.post(
            f"/api/webhooks/connections/{jira_conn['id']}", content=body, headers={"X-Hub-Signature": _sign(jira_secret, body)}
        )

    issue = {"key": "SHOP-9", "fields": {"summary": "Broken cart", "status": {"name": "To Do"},
                                         "issuetype": {"name": "Bug"}, "priority": {"name": "High"}}}
    post_jira({"webhookEvent": "jira:issue_created", "issue": issue})
    assert post_jira({"webhookEvent": "jira:issue_deleted", "issue": issue}).json()["status"] == "removed"

    ado_config = {"org_url": "https://dev.azure.com/acme", "project": "Shop", "pat": "pat"}
    ado_conn = _create(client, provider="azure-devops", config=ado_config)
    ado_secret = _enable(client, ado_conn["id"])["secret"]
    item = {"id": 77, "fields": {"System.Title": "Login loops", "System.State": "Active",
                                 "System.WorkItemType": "Bug", "System.CreatedDate": "2026-12-10T09:00:00Z"}}

    def post_ado(event):
        return client.post(
            f"/api/webhooks/connections/{ado_conn['id']}", json={"eventType": event, "resource": item},
            auth=("anyone", ado_secret),
        )

    post_ado("workitem.created")
    assert post_ado("workitem.deleted").json()["status"] == "removed"
    assert _removed_keys(client) == {"SHOP-9", "ADO-77"}
    # Restaurado da lixeira
    assert post_ado("workitem.restored").json()["status"] == "updated"
    assert _removed_keys(client) == {"SHOP-9"}
