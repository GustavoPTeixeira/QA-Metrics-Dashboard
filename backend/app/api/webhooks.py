import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.connectors import (
    ConnectorRequest,
    build_mapping,
    fetch_raw_tickets,
    process_ticket,
    resolve_connector,
    sync_tickets,
)
from app.api.deps import get_db
from app.api.ingest import verify_api_key
from app.db.models import Connection, Issue, utcnow
from app.integrations.alerts import dispatch_slack_alert, evaluate_governance_alerts
from app.integrations.connectors import (
    normalize,
    parse_azure_devops_webhook,
    parse_github_issue_webhook,
    parse_jira_issue_webhook,
)

from app.security import SecretUnreadable, decrypt_json

router = APIRouter(prefix="/webhooks", tags=["Webhooks & Alerts"])

# Webhooks de verdade raramente passam de algumas dezenas de KB
MAX_WEBHOOK_BYTES = 1_000_000


@router.post("/connections/{connection_id}", status_code=status.HTTP_200_OK)
async def connection_webhook(connection_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """
    Webhook de uma conexão salva. Sem X-API-Key: a ferramenta prova a origem do jeito dela
    (assinatura HMAC no GitHub e no Jira, senha Basic no Azure DevOps) com o segredo da conexão,
    e o ticket é traduzido com o mapping do time.
    """
    body = await request.body()
    if len(body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Payload too large")
    return await run_in_threadpool(_handle_connection_webhook, db, connection_id, request.headers, body)


def _handle_connection_webhook(db: Session, connection_id: str, headers: Any, body: bytes) -> dict[str, Any]:
    conn = db.get(Connection, connection_id)
    # Mesma resposta para conexão inexistente e webhook desligado: não revela quais ids existem
    if conn is None or not conn.webhook_secret_encrypted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Webhook not found")
    connector = resolve_connector(conn.provider)
    try:
        secret = decrypt_json(conn.webhook_secret_encrypted)["secret"]
    except SecretUnreadable:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Webhook secret can't be read; generate a new one in Connections."
        ) from None
    if not connector.verify_webhook(headers, body, secret):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook signature")

    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Webhook body must be JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Webhook body must be a JSON object")

    conn.last_webhook_at = utcnow()
    action = connector.webhook_action(headers, payload)
    if action == "delete":
        return _mark_removed_at_source(db, connector.parse_webhook(payload).external_key)
    if action != "ticket":
        db.commit()
        return {"status": action}

    mapping = build_mapping(connector, conn.mapping)
    return process_ticket(normalize(connector.parse_webhook(payload), mapping), db, connection_id=conn.id)


def _mark_removed_at_source(db: Session, external_key: str) -> dict[str, Any]:
    """Apagado na ferramenta: o ticket fica visível, mas sai das métricas."""
    issue = db.query(Issue).filter(Issue.external_key == external_key).one_or_none()
    if issue is None:
        db.commit()
        return {"status": "ignore"}
    if issue.removed_at_source_at is None:
        issue.removed_at_source_at = utcnow()
    db.commit()
    return {"status": "removed", "external_key": external_key}


class JiraSyncRequest(BaseModel):
    base_url: str
    email: str
    api_token: str
    project_key: str
    jql: str | None = None
    max_results: int = 50


class GitHubSyncRequest(BaseModel):
    repo_full_name: str
    token: str | None = None
    max_results: int = 50


class AzureDevOpsSyncRequest(BaseModel):
    org_url: str
    project: str
    pat: str
    max_results: int = 50


@router.post("/github", status_code=status.HTTP_200_OK, deprecated=True)
def handle_github_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return process_ticket(parse_github_issue_webhook(payload), db)


@router.post("/jira", status_code=status.HTTP_200_OK, deprecated=True)
def handle_jira_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return process_ticket(parse_jira_issue_webhook(payload), db)


@router.post("/azure-devops", status_code=status.HTTP_200_OK, deprecated=True)
def handle_azure_devops_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return process_ticket(parse_azure_devops_webhook(payload), db)


def _legacy_sync(provider: str, req: BaseModel, db: Session) -> dict[str, Any]:
    """Rotas antigas por ferramenta: delegam para o sync genérico com o mapping padrão."""
    data = req.model_dump()
    max_results = data.pop("max_results")
    connector = resolve_connector(provider)
    raw_tickets, mapping = fetch_raw_tickets(
        connector, ConnectorRequest(config=data, max_results=max_results), history=True
    )
    return sync_tickets(connector, raw_tickets, mapping, db)


@router.post("/sync/jira", status_code=status.HTTP_200_OK, deprecated=True)
def sync_jira_board(
    req: JiraSyncRequest,
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return {**_legacy_sync("jira", req, db), "project_key": req.project_key}


@router.post("/sync/github", status_code=status.HTTP_200_OK, deprecated=True)
def sync_github_board(
    req: GitHubSyncRequest,
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return {**_legacy_sync("github", req, db), "repo": req.repo_full_name}


@router.post("/sync/azure-devops", status_code=status.HTTP_200_OK, deprecated=True)
def sync_azure_devops_board(
    req: AzureDevOpsSyncRequest,
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return {**_legacy_sync("azure-devops", req, db), "project": req.project}


@router.post("/alerts/evaluate", status_code=status.HTTP_200_OK)
def trigger_governance_alerts(
    window_days: int = Query(60, ge=1, le=365, description="Historical window in days"),
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    alerts = evaluate_governance_alerts(db, window_days=window_days)
    results = []
    for a in alerts:
        dispatched = dispatch_slack_alert(a)
        results.append(
            {
                "alert_type": a.alert_type,
                "severity": a.severity,
                "title": a.title,
                "channel": a.channel,
                "dispatched": dispatched,
                "slack_payload": a.slack_payload,
            }
        )

    return {
        "window_days": window_days,
        "alerts_count": len(results),
        "alerts": results,
    }