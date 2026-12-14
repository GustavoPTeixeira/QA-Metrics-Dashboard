"""
Conexões salvas (M2): credenciais cifradas no servidor + mapping do time + status do último sync.

Credenciais nunca voltam pela API: a resposta lista quais estão salvas (saved_secrets),
não os valores. Ao editar, credencial vazia ou ausente mantém a salva.
"""
import logging
import secrets as token_generator
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, inspect, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.api.connectors import (
    SYNC_MAX_TICKETS,
    build_mapping,
    build_preview,
    fetch_tickets,
    load_config,
    resolve_connector,
    secret_fields,
    sync_tickets,
)
from app.api.deps import SessionLocal, get_db
from app.api.ingest import verify_api_key
from app.db.models import Connection, Issue, utcnow
from app.integrations.connectors import Connector, ConnectorError
from app.security import SecretUnreadable, decrypt_json, encrypt_json

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/connections", tags=["Connections"], dependencies=[Depends(verify_api_key)])

# Um sync marcado como rodando há mais tempo que isso é considerado perdido e pode ser refeito
STALE_SYNC_AFTER = timedelta(hours=2)
INTERRUPTED_SYNC = "Interrupted: the server restarted during the sync. Run it again."

UNREADABLE_CREDENTIALS = (
    "Saved credentials can't be read (the encryption key changed). Edit the connection and enter them again."
)


class ConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    provider: str
    config: dict[str, Any]
    # Override do time sobre o mapping padrão (ex.: {"status_map": {"Pronto p/ QA": "Resolved"}})
    mapping: dict[str, Any] | None = None


class ConnectionUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    # Parcial: credencial vazia ou ausente mantém a salva
    config: dict[str, Any] | None = None
    # Substitui o override salvo; {} volta ao mapping padrão
    mapping: dict[str, Any] | None = None


class ConnectionPreviewRequest(BaseModel):
    # Mudanças ainda não salvas, para testar antes de gravar
    config: dict[str, Any] | None = None
    mapping: dict[str, Any] | None = None
    max_results: int = Field(50, ge=1, le=500)


class ConnectionSyncRequest(BaseModel):
    max_results: int = Field(SYNC_MAX_TICKETS, ge=1, le=SYNC_MAX_TICKETS)


def _get(db: Session, connection_id: str) -> Connection:
    conn = db.get(Connection, connection_id)
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")
    return conn


def _saved_config(conn: Connection) -> dict[str, Any] | None:
    try:
        return decrypt_json(conn.config_encrypted)
    except SecretUnreadable:
        return None


def _merge_config(connector: Connector, saved: dict[str, Any], incoming: dict[str, Any] | None) -> dict[str, Any]:
    secrets = secret_fields(connector)
    merged = dict(saved)
    for key, value in (incoming or {}).items():
        if key in secrets and value in (None, ""):
            continue
        merged[key] = value
    return merged


def _validated_config(connector: Connector, data: dict[str, Any]) -> dict[str, Any]:
    return load_config(connector, data).model_dump(mode="json")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    # SQLite devolve datetimes sem fuso; tudo é gravado em UTC, e o navegador precisa saber disso
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def serialize(conn: Connection, ticket_count: int) -> dict[str, Any]:
    connector = resolve_connector(conn.provider)
    secrets = secret_fields(connector)
    config = _saved_config(conn)
    last_sync = None
    if conn.last_sync_at:
        last_sync = {
            "at": _iso(conn.last_sync_at),
            "status": conn.last_sync_status,
            "message": conn.last_sync_message,
            "total": conn.last_sync_total,
            "created": conn.last_sync_created,
            "updated": conn.last_sync_updated,
            "with_history": conn.last_sync_with_history,
        }
    return {
        "id": conn.id,
        "name": conn.name,
        "provider": conn.provider,
        "provider_label": connector.label,
        "config": {k: v for k, v in (config or {}).items() if k not in secrets},
        "saved_secrets": sorted(k for k in secrets if (config or {}).get(k)),
        "credentials_ok": config is not None,
        "mapping": conn.mapping or {},
        "created_at": _iso(conn.created_at),
        "updated_at": _iso(conn.updated_at),
        "ticket_count": ticket_count,
        "last_sync": last_sync,
        "sync_running": conn.sync_started_at is not None,
        "sync_started_at": _iso(conn.sync_started_at),
        "webhook": {
            "supported": connector.supports_webhooks,
            "enabled": conn.webhook_secret_encrypted is not None,
            # Relativo à URL pública da API; a ferramenta precisa alcançá-la
            "path": f"/api/webhooks/connections/{conn.id}",
            "last_received_at": _iso(conn.last_webhook_at),
            "setup": connector.webhook_setup,
        },
    }


def _ticket_count(db: Session, connection_id: str) -> int:
    return db.query(func.count(Issue.id)).filter(Issue.connection_id == connection_id).scalar() or 0


def _record_sync(conn: Connection, status_: str, message: str, result: dict[str, Any] | None = None) -> None:
    conn.last_sync_at = utcnow()
    conn.last_sync_status = status_
    conn.last_sync_message = message[:500]
    conn.last_sync_total = result["synced_total"] if result else None
    conn.last_sync_created = result["created"] if result else None
    conn.last_sync_updated = result["updated"] if result else None
    conn.last_sync_with_history = result["with_history"] if result else None


@router.get("")
def list_connections(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    counts = dict(
        db.query(Issue.connection_id, func.count(Issue.id))
        .filter(Issue.connection_id.isnot(None))
        .group_by(Issue.connection_id)
        .all()
    )
    connections = db.query(Connection).order_by(Connection.created_at.asc()).all()
    return [serialize(c, counts.get(c.id, 0)) for c in connections]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_connection(req: ConnectionCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        connector = resolve_connector(req.provider)
    except HTTPException:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown connector: {req.provider}") from None
    config = _validated_config(connector, req.config)
    build_mapping(connector, req.mapping)  # valida antes de gravar
    conn = Connection(
        name=req.name.strip(),
        provider=connector.provider.value,
        config_encrypted=encrypt_json(config),
        mapping=req.mapping or None,
    )
    db.add(conn)
    db.commit()
    return serialize(conn, 0)


@router.get("/{connection_id}")
def get_connection(connection_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    conn = _get(db, connection_id)
    return serialize(conn, _ticket_count(db, conn.id))


@router.patch("/{connection_id}")
def update_connection(connection_id: str, req: ConnectionUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    conn = _get(db, connection_id)
    connector = resolve_connector(conn.provider)
    if req.name is not None:
        conn.name = req.name.strip()
    if req.config is not None:
        saved = _saved_config(conn)
        if saved is None:
            # Sem a chave antiga só dá para regravar se todas as credenciais vierem de novo
            saved = {}
        conn.config_encrypted = encrypt_json(_validated_config(connector, _merge_config(connector, saved, req.config)))
    if req.mapping is not None:
        build_mapping(connector, req.mapping)
        conn.mapping = req.mapping or None
    db.commit()
    return serialize(conn, _ticket_count(db, conn.id))


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(connection_id: str, db: Session = Depends(get_db)) -> Response:
    """Remove a conexão e as credenciais; os tickets já importados ficam."""
    conn = _get(db, connection_id)
    db.query(Issue).filter(Issue.connection_id == conn.id).update({Issue.connection_id: None})
    db.delete(conn)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _config_for_use(conn: Connection, connector: Connector, incoming: dict[str, Any] | None = None):
    saved = _saved_config(conn)
    if saved is None and not incoming:
        raise HTTPException(status.HTTP_409_CONFLICT, UNREADABLE_CREDENTIALS)
    return load_config(connector, _merge_config(connector, saved or {}, incoming))


@router.post("/{connection_id}/preview")
def preview_connection(
    connection_id: str, req: ConnectionPreviewRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Preview com as credenciais salvas (e mudanças ainda não salvas, se vierem). Não grava nada."""
    conn = _get(db, connection_id)
    connector = resolve_connector(conn.provider)
    config = _config_for_use(conn, connector, req.config)
    mapping = build_mapping(connector, conn.mapping, req.mapping)
    try:
        raw_tickets = fetch_tickets(connector, config, mapping, req.max_results)
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{connector.label} preview failed: {exc}") from exc
    return build_preview(connector, raw_tickets, mapping)


@router.post("/{connection_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def sync_connection(
    connection_id: str,
    background: BackgroundTasks,
    req: ConnectionSyncRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Começa o sync em segundo plano e responde na hora; a tela acompanha por `sync_running`
    e `last_sync`. Se já há um sync rodando para a conexão, não começa outro.
    """
    conn = _get(db, connection_id)
    resolve_connector(conn.provider)
    if _saved_config(conn) is None:
        _record_sync(conn, "error", UNREADABLE_CREDENTIALS)
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, UNREADABLE_CREDENTIALS)

    # Marca como rodando num UPDATE condicional: duas chamadas ao mesmo tempo não começam dois syncs
    now = utcnow()
    started = (
        db.query(Connection)
        .filter(
            Connection.id == conn.id,
            or_(Connection.sync_started_at.is_(None), Connection.sync_started_at < now - STALE_SYNC_AFTER),
        )
        .update({Connection.sync_started_at: now}, synchronize_session=False)
    )
    db.commit()
    db.refresh(conn)
    if started:
        max_results = (req or ConnectionSyncRequest()).max_results
        background.add_task(run_sync, sessionmaker(bind=db.get_bind()), conn.id, max_results)
    return {"started": bool(started), "connection": serialize(conn, _ticket_count(db, conn.id))}


def run_sync(session_factory: Callable[[], Session], connection_id: str, max_results: int) -> None:
    """Executa o sync (fora da requisição) e registra o resultado na conexão, dando certo ou não."""
    db = session_factory()
    try:
        conn = db.get(Connection, connection_id)
        if conn is None:
            return
        try:
            connector = resolve_connector(conn.provider)
            config = _config_for_use(conn, connector)
            mapping = build_mapping(connector, conn.mapping)
            raw_tickets = fetch_tickets(connector, config, mapping, max_results, history=True)
            result = sync_tickets(connector, raw_tickets, mapping, db, connection_id=conn.id)
        except HTTPException as exc:
            _record_sync(conn, "error", str(exc.detail))
        except ConnectorError as exc:
            _record_sync(conn, "error", str(exc))
        except Exception:
            # O detalhe vai para o log do servidor; a tela recebe uma mensagem sem dados internos
            logger.exception("Sync of connection %s failed", connection_id)
            db.rollback()
            conn = db.get(Connection, connection_id)
            if conn is None:
                return
            _record_sync(conn, "error", "Unexpected error during the sync. Details are in the server log.")
        else:
            message = f"Synced {result['synced_total']} tickets"
            if result["with_history"] < result["synced_total"]:
                message += (
                    f"; change history imported for {result['with_history']}, "
                    "the rest have transitions rebuilt from their current status"
                )
            _record_sync(conn, "ok", message, result)
        conn.sync_started_at = None
        db.commit()
    finally:
        db.close()


def recover_interrupted_syncs(session_factory: Callable[[], Session] = SessionLocal) -> int:
    """No startup: syncs que estavam rodando quando o servidor caiu não vão terminar."""
    try:
        with session_factory() as db:
            if not inspect(db.get_bind()).has_table(Connection.__tablename__):
                return 0
            interrupted = db.query(Connection).filter(Connection.sync_started_at.isnot(None)).all()
            for conn in interrupted:
                _record_sync(conn, "error", INTERRUPTED_SYNC)
                conn.sync_started_at = None
            db.commit()
            return len(interrupted)
    except SQLAlchemyError:
        # Banco ainda sem a tabela/coluna (antes das migrations): nada a recuperar
        logger.warning("Could not check for interrupted syncs", exc_info=True)
        return 0


# ------------------------------------------------------------ webhook da conexão


@router.post("/{connection_id}/webhook")
def enable_webhook(connection_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """
    Gera (ou troca) o segredo do webhook. O segredo só aparece nesta resposta:
    depois fica cifrado e serve só para validar as chamadas da ferramenta.
    """
    conn = _get(db, connection_id)
    connector = resolve_connector(conn.provider)
    if not connector.supports_webhooks:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"{connector.label} webhooks aren't supported yet; use Sync now."
        )
    secret = token_generator.token_urlsafe(32)
    conn.webhook_secret_encrypted = encrypt_json({"secret": secret})
    db.commit()
    return {"secret": secret, "connection": serialize(conn, _ticket_count(db, conn.id))}


@router.delete("/{connection_id}/webhook")
def disable_webhook(connection_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    conn = _get(db, connection_id)
    conn.webhook_secret_encrypted = None
    db.commit()
    return serialize(conn, _ticket_count(db, conn.id))
