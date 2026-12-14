from typing import Any
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.connectors import ConnectorRequest, fetch_raw_tickets, get_connector, process_ticket, sync_tickets
from app.api.deps import get_db
from app.api.ingest import verify_api_key
from app.integrations.alerts import dispatch_slack_alert, evaluate_governance_alerts
from app.integrations.connectors import (
    parse_azure_devops_webhook,
    parse_github_issue_webhook,
    parse_jira_issue_webhook,
)

router = APIRouter(prefix="/webhooks", tags=["Webhooks & Alerts"])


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


@router.post("/github", status_code=status.HTTP_200_OK)
def handle_github_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return process_ticket(parse_github_issue_webhook(payload), db, api_key)


@router.post("/jira", status_code=status.HTTP_200_OK)
def handle_jira_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return process_ticket(parse_jira_issue_webhook(payload), db, api_key)


@router.post("/azure-devops", status_code=status.HTTP_200_OK)
def handle_azure_devops_webhook(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return process_ticket(parse_azure_devops_webhook(payload), db, api_key)


def _legacy_sync(provider: str, req: BaseModel, db: Session, api_key: str) -> dict[str, Any]:
    """Rotas antigas por ferramenta: delegam para o sync genérico com o mapping padrão."""
    data = req.model_dump()
    max_results = data.pop("max_results")
    connector = get_connector(provider)
    raw_tickets, mapping = fetch_raw_tickets(connector, ConnectorRequest(config=data, max_results=max_results))
    return sync_tickets(connector, raw_tickets, mapping, db, api_key)


@router.post("/sync/jira", status_code=status.HTTP_200_OK, deprecated=True)
def sync_jira_board(
    req: JiraSyncRequest,
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return {**_legacy_sync("jira", req, db, api_key), "project_key": req.project_key}


@router.post("/sync/github", status_code=status.HTTP_200_OK, deprecated=True)
def sync_github_board(
    req: GitHubSyncRequest,
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return {**_legacy_sync("github", req, db, api_key), "repo": req.repo_full_name}


@router.post("/sync/azure-devops", status_code=status.HTTP_200_OK, deprecated=True)
def sync_azure_devops_board(
    req: AzureDevOpsSyncRequest,
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    return {**_legacy_sync("azure-devops", req, db, api_key), "project": req.project}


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