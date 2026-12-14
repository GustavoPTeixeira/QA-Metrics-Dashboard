from collections import Counter
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.ingest import ingest_issue, verify_api_key
from app.domain.enums import IssueStatus, IssueType
from app.domain.schemas import IssueIngestPayload
from app.integrations.alerts import dispatch_slack_alert, evaluate_issue_instant_alert
from app.integrations.connectors import (
    CONNECTORS,
    Connector,
    ConnectorError,
    ConnectorMapping,
    RawTicket,
    get_connector,
    normalize,
    resolve_status,
)
from app.integrations.connectors.mapping import resolve_severity

router = APIRouter(prefix="/connectors", tags=["Connectors"])


class ConnectorRequest(BaseModel):
    config: dict[str, Any]
    # Override parcial do mapping padrão (ex.: {"status_map": {"Pronto p/ QA": "Resolved"}})
    mapping: dict[str, Any] | None = None
    max_results: int = Field(50, ge=1, le=500)


def process_ticket(normalized: IssueIngestPayload, db: Session, api_key: str) -> dict[str, Any]:
    """Grava o ticket e dispara o alerta de P1 quando ele nasce ou muda de status."""
    result = ingest_issue(payload=normalized, db=db, _=api_key)
    # Edições e re-syncs do mesmo ticket não devem repetir o page de P1
    alert = evaluate_issue_instant_alert(normalized) if result.get("status_changed") else None
    alert_dispatched = dispatch_slack_alert(alert) if alert else False
    return {
        **result,
        "external_key": normalized.external_key,
        "alert_triggered": alert is not None,
        "alert_type": alert.alert_type if alert else None,
        "alert_dispatched": alert_dispatched,
    }


def _resolve(provider: str) -> Connector:
    try:
        return get_connector(provider)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown connector: {provider}") from None


def fetch_raw_tickets(connector: Connector, req: ConnectorRequest) -> tuple[list[RawTicket], ConnectorMapping]:
    try:
        config = connector.config_model.model_validate(req.config)
    except ValidationError as exc:
        # Só local + mensagem: o "input" do erro poderia ecoar tokens
        errors = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"config": errors}) from None
    try:
        mapping = connector.default_mapping().merged(req.mapping)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Invalid mapping: {exc}") from None
    try:
        raw = connector.fetch(config, mapping, req.max_results)
    except (ConnectorError, httpx.HTTPError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{connector.label} sync failed: {exc}") from exc
    return raw, mapping


def sync_tickets(
    connector: Connector, raw_tickets: list[RawTicket], mapping: ConnectorMapping, db: Session, api_key: str
) -> dict[str, Any]:
    created = updated = 0
    for raw in raw_tickets:
        res = process_ticket(normalize(raw, mapping), db, api_key)
        if res["status"] == "created":
            created += 1
        else:
            updated += 1
    return {
        "provider": connector.provider.value,
        "synced_total": len(raw_tickets),
        "created": created,
        "updated": updated,
    }


@router.get("")
def list_connectors() -> list[dict[str, Any]]:
    """Ferramentas suportadas, com o formulário de configuração (JSON Schema) e o mapping padrão."""
    return [
        {
            "provider": c.provider.value,
            "label": c.label,
            "supports_webhooks": c.supports_webhooks,
            "config_schema": c.config_model.model_json_schema(),
            "default_mapping": c.default_mapping().model_dump(mode="json"),
        }
        for c in CONNECTORS.values()
    ]


@router.post("/{provider}/preview")
def preview_connector(
    provider: str,
    req: ConnectorRequest,
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Busca os tickets e mostra como seriam mapeados, sem gravar nada."""
    connector = _resolve(provider)
    raw_tickets, mapping = fetch_raw_tickets(connector, req)

    status_rows: dict[str, dict[str, Any]] = {}
    normalized = []
    for raw in raw_tickets:
        ticket = normalize(raw, mapping)
        normalized.append(ticket)
        mapped, origin = resolve_status(raw, mapping)
        key = raw.raw_status or "(none)"
        row = status_rows.setdefault(
            key, {"raw": key, "mapped": mapped.value, "mapped_by": origin, "count": 0}
        )
        row["count"] += 1
        # Labels podem mover tickets do mesmo status para lugares diferentes
        if row["mapped"] != mapped.value:
            row["mapped"], row["mapped_by"] = "Mixed", "label"

    unmapped = sorted(r["raw"] for r in status_rows.values() if r["mapped_by"] == "default")
    type_counts = Counter(t.issue_type.value for t in normalized)
    severity_counts = Counter(t.severity.value for t in normalized)

    warnings = []
    if unmapped:
        warnings.append(
            f"{len(unmapped)} status(es) aren't mapped and were treated as "
            f"{mapping.default_status.value}: {', '.join(unmapped)}."
        )
    if normalized and type_counts.get(IssueType.BUG.value, 0) == 0:
        warnings.append(
            "None of these tickets were classified as bugs, so they won't appear in defect metrics. "
            "Check the ticket types or bug labels."
        )
    if normalized and all(resolve_severity(raw, mapping) is None for raw in raw_tickets):
        warnings.append(
            f"No severity was found on any ticket; all default to {mapping.default_severity.value}."
        )

    return {
        "provider": connector.provider.value,
        "fetched": len(raw_tickets),
        "statuses": sorted(status_rows.values(), key=lambda r: -r["count"]),
        "unmapped_statuses": unmapped,
        "types": dict(type_counts),
        "severities": dict(severity_counts),
        "found_in": dict(Counter(t.found_in.value for t in normalized)),
        "modules": dict(Counter(t.module_name for t in normalized).most_common(10)),
        "warnings": warnings,
        "statuses_available": [s.value for s in IssueStatus],
        "sample": [
            {
                "external_key": t.external_key,
                "title": t.title,
                "raw_status": t.raw_status,
                "status": t.status.value,
                "severity": t.severity.value,
                "issue_type": t.issue_type.value,
                "found_in": t.found_in.value,
                "module_name": t.module_name,
                "source_url": t.source_url,
            }
            for t in normalized[:10]
        ],
    }


@router.post("/{provider}/sync")
def sync_connector(
    provider: str,
    req: ConnectorRequest,
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_api_key),
) -> dict[str, Any]:
    connector = _resolve(provider)
    raw_tickets, mapping = fetch_raw_tickets(connector, req)
    return sync_tickets(connector, raw_tickets, mapping, db, api_key)
