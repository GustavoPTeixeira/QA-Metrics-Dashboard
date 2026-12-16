"""M2 slice 1: conexões salvas (credenciais cifradas, mapping do time, status do sync) e migrations."""
import httpx
import pytest
from alembic import command
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, inspect, text

from app.db.base import Base
from app.db.migrate import _alembic_config, upgrade_database
from app.db.models import Connection, Issue
from app.domain.enums import IssueStatus
from app.integrations.connectors.base import http_client
from app.security import _fernet, decrypt_json

# Mesma API falsa do Trello e mesmo client dos testes de conectores
from test_connectors import API_HEADERS, TRELLO_CONFIG, TRELLO_TOKEN, client, trello_api  # noqa: F401

HEAD = "d5a9b3c7e2f1"


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setenv("CONNECTION_SECRET_KEY", Fernet.generate_key().decode())
    _fernet.cache_clear()
    yield
    _fernet.cache_clear()


def _create(client, **overrides):
    body = {"name": "QA board", "provider": "trello", "config": TRELLO_CONFIG, **overrides}
    res = client.post("/api/connections", json=body, headers=API_HEADERS)
    assert res.status_code == 201, res.text
    return res.json()


def _sync(client, connection_id, **body):
    """Dispara o sync (202) e devolve a conexão depois dele; o TestClient roda a tarefa antes de responder."""
    res = client.post(f"/api/connections/{connection_id}/sync", json=body or None, headers=API_HEADERS)
    assert res.status_code == 202, res.text
    assert res.json()["started"] is True and res.json()["connection"]["sync_running"] is True
    after = client.get(f"/api/connections/{connection_id}", headers=API_HEADERS)
    assert after.json()["sync_running"] is False
    return after


def _use_trello(monkeypatch, seen=None, fail_status=None):
    monkeypatch.setattr(
        "app.integrations.connectors.trello.http_client",
        lambda transport=None, **kw: http_client(trello_api(seen, fail_status=fail_status), **kw),
    )


# ---------------------------------------------------------------- CRUD


def test_create_stores_credentials_encrypted_and_never_returns_them(client):
    conn = _create(client)

    assert conn["provider"] == "trello" and conn["provider_label"] == "Trello"
    assert conn["config"] == {"board": TRELLO_CONFIG["board"]}
    assert conn["saved_secrets"] == ["api_key", "token"]
    assert conn["credentials_ok"] is True
    assert conn["last_sync"] is None and conn["ticket_count"] == 0

    for res in (
        client.get("/api/connections", headers=API_HEADERS),
        client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS),
    ):
        assert res.status_code == 200
        assert TRELLO_TOKEN not in res.text and "key123" not in res.text

    with client.session_factory() as session:
        row = session.get(Connection, conn["id"])
        assert TRELLO_TOKEN not in row.config_encrypted
        assert decrypt_json(row.config_encrypted)["token"] == TRELLO_TOKEN


def test_connection_endpoints_require_api_key(client):
    conn = _create(client)
    wrong = {"X-API-Key": "wrong"}
    assert client.get("/api/connections", headers=wrong).status_code == 401
    assert client.get(f"/api/connections/{conn['id']}", headers=wrong).status_code == 401
    assert client.post(f"/api/connections/{conn['id']}/sync", headers=wrong).status_code == 401
    assert client.delete(f"/api/connections/{conn['id']}", headers=wrong).status_code == 401


def test_create_validates_provider_config_and_mapping_without_echoing_secrets(client):
    post = lambda body: client.post("/api/connections", json=body, headers=API_HEADERS)  # noqa: E731
    assert post({"name": "x", "provider": "linear", "config": {}}).status_code == 422

    res = post({"name": "x", "provider": "trello", "config": {"board": "AbCd1234", "api_key": TRELLO_TOKEN}})
    assert res.status_code == 422
    assert TRELLO_TOKEN not in res.text

    res = post({"name": "x", "provider": "trello", "config": TRELLO_CONFIG, "mapping": {"status_map": {"Done": "Shipped"}}})
    assert res.status_code == 422
    assert client.get("/api/connections", headers=API_HEADERS).json() == []


def test_update_keeps_saved_secrets_when_left_blank(client):
    conn = _create(client)
    url = f"/api/connections/{conn['id']}"

    res = client.patch(
        url,
        json={"name": "Renamed", "config": {"board": "AbCd1234", "api_key": "", "token": ""}},
        headers=API_HEADERS,
    )
    assert res.status_code == 200
    assert res.json()["name"] == "Renamed"
    assert res.json()["config"] == {"board": "AbCd1234"}

    with client.session_factory() as session:
        saved = decrypt_json(session.get(Connection, conn["id"]).config_encrypted)
    assert saved == {"board": "AbCd1234", "api_key": "key123", "token": TRELLO_TOKEN}

    client.patch(url, json={"config": {"token": "new-token"}}, headers=API_HEADERS)
    with client.session_factory() as session:
        assert decrypt_json(session.get(Connection, conn["id"]).config_encrypted)["token"] == "new-token"

    res = client.patch(url, json={"mapping": {"status_map": {"Blocked": "In Progress"}}}, headers=API_HEADERS)
    assert res.json()["mapping"] == {"status_map": {"Blocked": "In Progress"}}
    assert client.patch(url, json={"mapping": {"status_map": {"x": "Nope"}}}, headers=API_HEADERS).status_code == 422
    assert client.patch(url, json={"mapping": {}}, headers=API_HEADERS).json()["mapping"] == {}

    assert client.patch("/api/connections/missing", json={}, headers=API_HEADERS).status_code == 404


# ---------------------------------------------------------------- preview / sync


def test_preview_uses_saved_credentials_and_tryout_mapping_without_saving(client, monkeypatch):
    seen: list[httpx.Request] = []
    _use_trello(monkeypatch, seen)
    conn = _create(client)

    res = client.post(f"/api/connections/{conn['id']}/preview", json={}, headers=API_HEADERS)
    assert res.status_code == 200
    assert res.json()["unmapped_statuses"] == ["Blocked"]
    assert seen and all(TRELLO_TOKEN in r.headers["Authorization"] for r in seen)

    res = client.post(
        f"/api/connections/{conn['id']}/preview",
        json={"mapping": {"status_map": {"Blocked": "In Progress"}}},
        headers=API_HEADERS,
    )
    assert res.json()["unmapped_statuses"] == []

    # Nada gravado: nem tickets, nem mapping, nem status de sync
    after = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).json()
    assert after["mapping"] == {} and after["last_sync"] is None
    assert client.get("/api/metrics/issues").json() == []


def test_sync_uses_saved_mapping_links_tickets_and_records_status(client):
    conn = _create(client, mapping={"status_map": {"Blocked": "In Progress"}})

    after = _sync(client, conn["id"]).json()
    assert after["ticket_count"] == 4
    last = after["last_sync"]
    assert last["status"] == "ok" and (last["total"], last["created"], last["updated"]) == (4, 4, 0)
    assert last["with_history"] == 4
    # Com fuso: o navegador calcula "há 5 min" a partir disso
    assert last["at"].endswith("+00:00")

    assert last["kind"] == "full"

    # "Full resync": busca tudo de novo mesmo com um sync recente
    last = _sync(client, conn["id"], max_results=500, full=True).json()["last_sync"]
    assert (last["created"], last["updated"]) == (0, 4) and last["kind"] == "full"

    with client.session_factory() as session:
        issues = session.query(Issue).all()
        assert {i.connection_id for i in issues} == {conn["id"]}
        blocked = session.query(Issue).filter(Issue.external_key == "TRELLO-bbb222").one()
        assert blocked.status == IssueStatus.IN_PROGRESS

    [listed] = client.get("/api/connections", headers=API_HEADERS).json()
    assert listed["ticket_count"] == 4 and listed["last_sync"]["status"] == "ok"


def test_failed_sync_is_recorded_without_leaking_credentials(client, monkeypatch):
    conn = _create(client)
    _use_trello(monkeypatch, fail_status=401)

    after = _sync(client, conn["id"])
    last = after.json()["last_sync"]
    assert last["status"] == "error" and "HTTP 401" in last["message"]
    assert last["total"] is None
    assert TRELLO_TOKEN not in after.text


def test_credentials_saved_with_another_key_ask_to_be_entered_again(client, monkeypatch):
    conn = _create(client)
    url = f"/api/connections/{conn['id']}"

    monkeypatch.setenv("CONNECTION_SECRET_KEY", Fernet.generate_key().decode())
    _fernet.cache_clear()

    got = client.get(url, headers=API_HEADERS).json()
    assert got["credentials_ok"] is False and got["saved_secrets"] == [] and got["config"] == {}

    res = client.post(f"{url}/sync", headers=API_HEADERS)
    assert res.status_code == 409
    assert client.get(url, headers=API_HEADERS).json()["last_sync"]["status"] == "error"

    # Blank secrets can't be kept any more: the form must send them again
    assert client.patch(url, json={"config": {"board": "AbCd1234"}}, headers=API_HEADERS).status_code == 422
    res = client.patch(url, json={"config": TRELLO_CONFIG}, headers=API_HEADERS)
    assert res.json()["credentials_ok"] is True
    assert _sync(client, conn["id"]).json()["last_sync"]["status"] == "ok"


def test_delete_removes_connection_but_keeps_imported_tickets(client):
    conn = _create(client)
    _sync(client, conn["id"])

    res = client.delete(f"/api/connections/{conn['id']}", headers=API_HEADERS)
    assert res.status_code == 204
    assert client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).status_code == 404
    assert client.delete(f"/api/connections/{conn['id']}", headers=API_HEADERS).status_code == 404

    with client.session_factory() as session:
        issues = session.query(Issue).all()
        assert len(issues) == 4
        assert {i.connection_id for i in issues} == {None}


# ---------------------------------------------------------------- migrations


def _url(tmp_path, name="qa.db") -> str:
    return f"sqlite:///{(tmp_path / name).as_posix()}"


def _revision(url: str) -> str:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    finally:
        engine.dispose()


def test_migrations_upgrade_downgrade_and_match_models(tmp_path):
    url = _url(tmp_path)
    upgrade_database(url)
    assert _revision(url) == HEAD

    cfg = _alembic_config(url)
    command.check(cfg)  # Models e migrations não divergem

    command.downgrade(cfg, "a1f3c9e2b7d4")
    engine = create_engine(url)
    try:
        inspector = inspect(engine)
        assert "connections" not in inspector.get_table_names()
        assert "connection_id" not in {c["name"] for c in inspector.get_columns("issues")}
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    assert _revision(url) == HEAD


def test_upgrade_marks_legacy_create_all_databases(tmp_path):
    # Banco criado pelo create_all antigo, já com o schema atual: só marca a revisão
    url = _url(tmp_path, "current.db")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    upgrade_database(url)
    assert _revision(url) == HEAD

    # Banco de antes das conexões salvas e sem histórico: marca a1f3 e aplica o resto
    url = _url(tmp_path, "older.db")
    cfg = _alembic_config(url)
    command.upgrade(cfg, "a1f3c9e2b7d4")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE alembic_version"))
    engine.dispose()

    upgrade_database(url)
    assert _revision(url) == HEAD
    engine = create_engine(url)
    try:
        inspector = inspect(engine)
        assert "connections" in inspector.get_table_names()
        assert "connection_id" in {c["name"] for c in inspector.get_columns("issues")}
    finally:
        engine.dispose()
