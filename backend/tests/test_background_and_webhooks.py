"""M2 slice 3: sync em segundo plano e webhooks por conexão (assinatura + mapping do time)."""
import base64
import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet

from app.api.connections import INTERRUPTED_SYNC, recover_interrupted_syncs
from app.db.models import Connection, Issue, utcnow
from app.security import _fernet

from test_connectors import API_HEADERS, TRELLO_CONFIG, TRELLO_TOKEN, client  # noqa: F401


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setenv("CONNECTION_SECRET_KEY", Fernet.generate_key().decode())
    _fernet.cache_clear()
    yield
    _fernet.cache_clear()


def _create(client, provider="trello", config=None, mapping=None):
    body = {"name": f"{provider} connection", "provider": provider, "config": config or TRELLO_CONFIG}
    if mapping:
        body["mapping"] = mapping
    res = client.post("/api/connections", json=body, headers=API_HEADERS)
    assert res.status_code == 201, res.text
    return res.json()


def _set_started(client, connection_id, started_at):
    with client.session_factory() as session:
        session.get(Connection, connection_id).sync_started_at = started_at
        session.commit()


# ---------------------------------------------------------------- sync em segundo plano


def test_sync_does_not_start_twice_but_recovers_stale_runs(client):
    conn = _create(client)
    url = f"/api/connections/{conn['id']}/sync"

    _set_started(client, conn["id"], utcnow() - timedelta(minutes=5))
    res = client.post(url, headers=API_HEADERS)
    assert res.status_code == 202 and res.json()["started"] is False
    assert res.json()["connection"]["sync_running"] is True
    assert client.get("/api/metrics/issues").json() == []

    # Marcado como rodando há horas: o processo que rodava morreu, pode começar de novo
    _set_started(client, conn["id"], utcnow() - timedelta(hours=3))
    res = client.post(url, headers=API_HEADERS)
    assert res.json()["started"] is True
    after = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).json()
    assert after["sync_running"] is False and after["last_sync"]["status"] == "ok"


def test_unexpected_sync_errors_are_recorded_without_internal_details(client, monkeypatch):
    conn = _create(client)

    def boom(*args, **kwargs):
        raise RuntimeError(f"database exploded near {TRELLO_TOKEN}")

    monkeypatch.setattr("app.api.connections.sync_tickets", boom)
    client.post(f"/api/connections/{conn['id']}/sync", headers=API_HEADERS)

    after = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS)
    assert after.json()["sync_running"] is False
    last = after.json()["last_sync"]
    assert last["status"] == "error" and "server log" in last["message"]
    assert "exploded" not in after.text and TRELLO_TOKEN not in after.text


def test_startup_marks_syncs_interrupted_by_a_restart(client):
    conn = _create(client)
    _set_started(client, conn["id"], utcnow())

    assert recover_interrupted_syncs(client.session_factory) == 1
    after = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).json()
    assert after["sync_running"] is False
    assert after["last_sync"]["status"] == "error"
    assert after["last_sync"]["message"] == INTERRUPTED_SYNC


# ---------------------------------------------------------------- webhooks: segredo


GITHUB_CONFIG = {"repo_full_name": "acme/shop", "token": "gh-token"}


def _enable(client, connection_id):
    res = client.post(f"/api/connections/{connection_id}/webhook", headers=API_HEADERS)
    assert res.status_code == 200, res.text
    return res.json()


def test_webhook_secret_is_shown_once_and_can_be_rotated_or_disabled(client):
    conn = _create(client, "github", GITHUB_CONFIG)
    assert conn["webhook"]["supported"] is True and conn["webhook"]["enabled"] is False
    assert "Webhooks" in conn["webhook"]["setup"]

    first = _enable(client, conn["id"])
    assert len(first["secret"]) >= 32
    assert first["connection"]["webhook"]["enabled"] is True
    assert first["connection"]["webhook"]["path"] == f"/api/webhooks/connections/{conn['id']}"

    listed = client.get("/api/connections", headers=API_HEADERS)
    assert first["secret"] not in listed.text

    second = _enable(client, conn["id"])
    assert second["secret"] != first["secret"]

    off = client.delete(f"/api/connections/{conn['id']}/webhook", headers=API_HEADERS).json()
    assert off["webhook"]["enabled"] is False

    trello = _create(client)
    res = client.post(f"/api/connections/{trello['id']}/webhook", headers=API_HEADERS)
    assert res.status_code == 400 and "Sync now" in res.json()["detail"]

    assert client.post(f"/api/connections/{conn['id']}/webhook", headers={"X-API-Key": "wrong"}).status_code == 401


# ---------------------------------------------------------------- webhooks: recebendo


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _github_issue_event(action="opened", label="area:Payments") -> dict:
    return {
        "action": action,
        "issue": {
            "number": 42, "title": "Card declined twice", "state": "open",
            "labels": [{"name": "bug"}, {"name": "sev1"}, {"name": label}],
            "html_url": "https://github.com/acme/shop/issues/42",
            "created_at": "2026-12-14T10:00:00Z", "user": {"login": "maria"},
        },
        "repository": {"name": "shop", "full_name": "acme/shop"},
        "sender": {"login": "maria"},
    }


def _post_github(client, conn_id, secret, payload, event="issues", signature=None):
    body = json.dumps(payload).encode()
    headers = {"X-GitHub-Event": event, "Content-Type": "application/json"}
    headers["X-Hub-Signature-256"] = signature if signature is not None else _sign(secret, body)
    return client.post(f"/api/webhooks/connections/{conn_id}", content=body, headers=headers)


def test_github_webhook_is_verified_and_uses_the_team_mapping(client, monkeypatch):
    monkeypatch.setattr("app.api.connectors.dispatch_slack_alert", lambda alert: False)
    # O time usa "area:" como prefixo de módulo, não o "module:" padrão
    conn = _create(client, "github", GITHUB_CONFIG, mapping={"module_label_prefix": "area:"})
    secret = _enable(client, conn["id"])["secret"]

    ping = _post_github(client, conn["id"], secret, {"zen": "Keep it simple"}, event="ping")
    assert ping.status_code == 200 and ping.json() == {"status": "ping"}

    res = _post_github(client, conn["id"], secret, _github_issue_event())
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "created"

    with client.session_factory() as session:
        issue = session.query(Issue).one()
        assert issue.external_key == "GH-shop-42"
        assert issue.connection_id == conn["id"]
    tickets = client.get("/api/metrics/issues").json()
    assert tickets[0]["module_name"] == "Payments"

    after = client.get(f"/api/connections/{conn['id']}", headers=API_HEADERS).json()
    assert after["webhook"]["last_received_at"] is not None
    assert after["ticket_count"] == 1

    # Eventos que não são de issue não viram ticket
    assert _post_github(client, conn["id"], secret, {"ref": "main"}, event="push").json() == {"status": "ignore"}


def test_webhook_rejects_bad_signatures_unknown_connections_and_old_secrets(client, monkeypatch):
    conn = _create(client, "github", GITHUB_CONFIG)
    url = f"/api/webhooks/connections/{conn['id']}"
    payload = _github_issue_event()

    # Webhook ainda desligado: mesma resposta de conexão inexistente
    assert _post_github(client, conn["id"], "x", payload).status_code == 404
    assert client.post("/api/webhooks/connections/nope", content=b"{}").status_code == 404

    old_secret = _enable(client, conn["id"])["secret"]
    new_secret = _enable(client, conn["id"])["secret"]
    assert _post_github(client, conn["id"], old_secret, payload).status_code == 401
    assert _post_github(client, conn["id"], new_secret, payload, signature="").status_code == 401
    assert _post_github(client, conn["id"], new_secret, payload, signature="sha256=deadbeef").status_code == 401
    # A chave de ingestão não substitui a assinatura
    assert client.post(url, json=payload, headers={**API_HEADERS, "X-GitHub-Event": "issues"}).status_code == 401
    assert client.get("/api/metrics/issues").json() == []

    # Chave de criptografia trocada: o segredo não pode ser lido, então nada passa
    monkeypatch.setenv("CONNECTION_SECRET_KEY", Fernet.generate_key().decode())
    _fernet.cache_clear()
    res = _post_github(client, conn["id"], new_secret, payload)
    assert res.status_code == 401 and "generate a new one" in res.json()["detail"]


def test_jira_webhook_signature_and_event_filter(client, monkeypatch):
    monkeypatch.setattr("app.api.connectors.dispatch_slack_alert", lambda alert: False)
    jira_config = {"base_url": "https://acme.atlassian.net", "email": "qa@acme.io", "api_token": "t", "project_key": "SHOP"}
    conn = _create(client, "jira", jira_config)
    secret = _enable(client, conn["id"])["secret"]

    def post(payload):
        body = json.dumps(payload).encode()
        return client.post(
            f"/api/webhooks/connections/{conn['id']}", content=body, headers={"X-Hub-Signature": _sign(secret, body)}
        )

    issue = {"key": "SHOP-9", "fields": {"summary": "Broken cart", "status": {"name": "In Progress"},
                                         "issuetype": {"name": "Bug"}, "priority": {"name": "High"}}}
    assert post({"webhookEvent": "jira:issue_updated", "issue": issue}).json()["status"] == "created"
    assert post({"webhookEvent": "jira:issue_deleted", "issue": issue}).json() == {"status": "ignore"}
    assert post({"webhookEvent": "comment_created", "comment": {}}).json() == {"status": "ignore"}


def test_azure_devops_webhook_uses_basic_auth_and_full_revision(client, monkeypatch):
    monkeypatch.setattr("app.api.connectors.dispatch_slack_alert", lambda alert: False)
    ado_config = {"org_url": "https://dev.azure.com/acme", "project": "Shop", "pat": "pat"}
    conn = _create(client, "azure-devops", ado_config)
    secret = _enable(client, conn["id"])["secret"]

    # workitem.updated: "fields" só tem o que mudou; o item completo vem em "revision"
    payload = {
        "eventType": "workitem.updated",
        "resource": {
            "workItemId": 77,
            "fields": {"System.State": {"oldValue": "New", "newValue": "Active"}},
            "revision": {"id": 77, "fields": {
                "System.Title": "Login loops", "System.State": "Active", "System.WorkItemType": "Bug",
                "System.CreatedDate": "2026-12-10T09:00:00Z"},
                "url": "https://dev.azure.com/acme/_apis/wit/workItems/77/revisions/3"},
        },
    }

    def post(password):
        auth = base64.b64encode(f"anyone:{password}".encode()).decode()
        return client.post(
            f"/api/webhooks/connections/{conn['id']}", json=payload, headers={"Authorization": f"Basic {auth}"}
        )

    assert post("wrong").status_code == 401
    res = post(secret)
    assert res.status_code == 200 and res.json()["status"] == "created"
    ticket = client.get("/api/metrics/issues").json()[0]
    assert ticket["title"] == "Login loops" and ticket["status"] == "In Progress"
    assert ticket["source_url"] == "https://dev.azure.com/acme/_workitems/edit/77"
