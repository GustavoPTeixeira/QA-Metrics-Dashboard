import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.ingest import upsert_issue, verify_api_key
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
from app.integrations.connectors.mapping import resolve_module, resolve_severity

router = APIRouter(prefix="/connectors", tags=["Connectors"])

# Teto de tickets por sync (o preview usa 50). Projetos maiores: aumente via env.
SYNC_MAX_TICKETS = int(os.getenv("SYNC_MAX_TICKETS", "5000"))
# Num import em lote, ticket criado antes disso é histórico, não incidente novo
NEW_TICKET_WINDOW = timedelta(hours=24)


class ConnectorRequest(BaseModel):
    config: dict[str, Any]
    # Override parcial do mapping padrão (ex.: {"status_map": {"Pronto p/ QA": "Resolved"}})
    mapping: dict[str, Any] | None = None
    max_results: int = Field(50, ge=1, le=SYNC_MAX_TICKETS)


def _is_recent(created_at: datetime | None) -> bool:
    if created_at is None:
        return True
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - created_at <= NEW_TICKET_WINDOW


def process_ticket(
    normalized: IssueIngestPayload, db: Session, connection_id: str | None = None, bulk: bool = False
) -> dict[str, Any]:
    """
    Grava o ticket e dispara o alerta de P1 quando ele nasce ou muda de status.
    `bulk` (sync): um ticket antigo importado pela primeira vez não é incidente novo e não alerta.
    """
    result = upsert_issue(db, normalized, connection_id=connection_id)
    # Edições e re-syncs do mesmo ticket não devem repetir o page de P1
    should_alert = result.get("status_changed") and not (
        bulk and result["status"] == "created" and not _is_recent(normalized.created_at)
    )
    alert = evaluate_issue_instant_alert(normalized) if should_alert else None
    alert_dispatched = dispatch_slack_alert(alert) if alert else False
    return {
        **result,
        "external_key": normalized.external_key,
        "alert_triggered": alert is not None,
        "alert_type": alert.alert_type if alert else None,
        "alert_dispatched": alert_dispatched,
    }


def resolve_connector(provider: str) -> Connector:
    try:
        return get_connector(provider)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown connector: {provider}") from None


def secret_fields(connector: Connector) -> set[str]:
    """Campos de credencial (format=password): nunca voltam pela API."""
    properties = connector.config_model.model_json_schema().get("properties", {})
    return {name for name, field in properties.items() if field.get("format") == "password"}


def load_config(connector: Connector, data: dict[str, Any]) -> BaseModel:
    try:
        return connector.config_model.model_validate(data)
    except ValidationError as exc:
        # Só local + mensagem: o "input" do erro poderia ecoar tokens
        errors = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"config": errors}) from None


def build_mapping(connector: Connector, *overrides: dict[str, Any] | None) -> ConnectorMapping:
    """Mapping padrão do conector + overrides em ordem (ex.: o salvo do time, depois um teste no preview)."""
    try:
        mapping = connector.default_mapping()
        for override in overrides:
            mapping = mapping.merged(override)
        return mapping
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Invalid mapping: {exc}") from None


def fetch_tickets(
    connector: Connector,
    config: BaseModel,
    mapping: ConnectorMapping,
    max_results: int,
    history: bool = False,
    updated_since: datetime | None = None,
) -> list[RawTicket]:
    """Busca na ferramenta; qualquer falha vira ConnectorError com mensagem segura para exibir."""
    try:
        return connector.fetch(config, mapping, max_results, history=history, updated_since=updated_since)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"Could not reach {connector.label}: {exc}") from exc


def fetch_raw_tickets(
    connector: Connector, req: ConnectorRequest, history: bool = False
) -> tuple[list[RawTicket], ConnectorMapping]:
    config = load_config(connector, req.config)
    mapping = build_mapping(connector, req.mapping)
    try:
        return fetch_tickets(connector, config, mapping, req.max_results, history), mapping
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{connector.label} sync failed: {exc}") from exc


def sync_tickets(
    connector: Connector,
    raw_tickets: list[RawTicket],
    mapping: ConnectorMapping,
    db: Session,
    connection_id: str | None = None,
    seen_keys: set[str] | None = None,
) -> dict[str, Any]:
    """`seen_keys`, se vier, recebe as chaves gravadas (para achar os tickets que sumiram da ferramenta)."""
    created = updated = 0
    for raw in raw_tickets:
        ticket = normalize(raw, mapping)
        if seen_keys is not None:
            seen_keys.add(ticket.external_key)
        res = process_ticket(ticket, db, connection_id, bulk=True)
        if res["status"] == "created":
            created += 1
        else:
            updated += 1
    return {
        "provider": connector.provider.value,
        "synced_total": len(raw_tickets),
        "created": created,
        "updated": updated,
        # Tickets com o histórico real da ferramenta; os outros têm as transições reconstruídas
        "with_history": sum(1 for raw in raw_tickets if raw.history is not None),
    }


def build_preview(connector: Connector, raw_tickets: list[RawTicket], mapping: ConnectorMapping) -> dict[str, Any]:
    """Como os tickets seriam mapeados, com alertas para o que precisa de atenção do time."""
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
    # Sem parte do sistema na ferramenta: esses tickets vão para o grupo padrão ("No epic")
    without_module = sum(1 for raw in raw_tickets if resolve_module(raw, mapping)[0] is None)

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
    if normalized and without_module == len(normalized):
        warnings.append(
            f'None of these tickets has a part of the system, so all of them go to "{mapping.default_module}". '
            'Check "Part of the system from".'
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
        "without_module": without_module,
        "default_module": mapping.default_module,
        # Marcas de repetição que o time já usa: conferem a label e os tipos de link escolhidos
        "with_recurring_label": sum(1 for t in normalized if t.recurring_label),
        "with_duplicate_link": sum(1 for t in normalized if t.duplicate_links),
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


@router.post("/{provider}/preview")
def preview_connector(
    provider: str,
    req: ConnectorRequest,
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Busca os tickets e mostra como seriam mapeados, sem gravar nada."""
    connector = resolve_connector(provider)
    raw_tickets, mapping = fetch_raw_tickets(connector, req)
    return build_preview(connector, raw_tickets, mapping)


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
            "module_sources": [{"value": value, "label": text} for value, text in c.module_sources],
            "supports_duplicate_links": c.supports_duplicate_links,
        }
        for c in CONNECTORS.values()
    ]


@router.post("/{provider}/sync")
def sync_connector(
    provider: str,
    req: ConnectorRequest,
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    connector = resolve_connector(provider)
    raw_tickets, mapping = fetch_raw_tickets(connector, req, history=True)
    return sync_tickets(connector, raw_tickets, mapping, db)
