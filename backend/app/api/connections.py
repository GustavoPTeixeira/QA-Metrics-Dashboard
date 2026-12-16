"""
Conexões salvas (M2): credenciais cifradas no servidor + mapping do time + status do último sync.

Credenciais nunca voltam pela API: a resposta lista quais estão salvas (saved_secrets),
não os valores. Ao editar, credencial vazia ou ausente mantém a salva.
"""
import logging
import os
import secrets as token_generator
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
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

# Sync automático: incremental (só o que mudou) no intervalo da conexão, completo uma vez por dia
DEFAULT_SYNC_INTERVAL = 30
MIN_SYNC_INTERVAL = 5
MAX_SYNC_INTERVAL = 24 * 60
FULL_SYNC_EVERY = timedelta(hours=24)
# Busca a partir de um pouco antes do último sync: cobre relógios fora de sincronia e atrasos de indexação
INCREMENTAL_OVERLAP = timedelta(minutes=10)
REMOVAL_CHUNK = 500

UNREADABLE_CREDENTIALS = (
    "Saved credentials can't be read (the encryption key changed). Edit the connection and enter them again."
)


def scheduler_enabled() -> bool:
    """SYNC_SCHEDULER=0 desliga o sync automático no servidor inteiro (o manual continua)."""
    return os.getenv("SYNC_SCHEDULER", "1").strip() != "0"


def _check_interval(value: int | None) -> int | None:
    if value is None or value == 0 or MIN_SYNC_INTERVAL <= value <= MAX_SYNC_INTERVAL:
        return value
    raise ValueError(f"Use 0 (off) or between {MIN_SYNC_INTERVAL} and {MAX_SYNC_INTERVAL} minutes")


class ConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    provider: str
    config: dict[str, Any]
    # Override do time sobre o mapping padrão (ex.: {"status_map": {"Pronto p/ QA": "Resolved"}})
    mapping: dict[str, Any] | None = None
    # Minutos entre syncs automáticos; 0 desliga
    sync_interval_minutes: int = DEFAULT_SYNC_INTERVAL

    _interval = field_validator("sync_interval_minutes")(_check_interval)


class ConnectionUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    # Parcial: credencial vazia ou ausente mantém a salva
    config: dict[str, Any] | None = None
    # Substitui o override salvo; {} volta ao mapping padrão
    mapping: dict[str, Any] | None = None
    sync_interval_minutes: int | None = None

    _interval = field_validator("sync_interval_minutes")(_check_interval)


class ConnectionPreviewRequest(BaseModel):
    # Mudanças ainda não salvas, para testar antes de gravar
    config: dict[str, Any] | None = None
    mapping: dict[str, Any] | None = None
    max_results: int = Field(50, ge=1, le=500)


class ConnectionSyncRequest(BaseModel):
    max_results: int = Field(SYNC_MAX_TICKETS, ge=1, le=SYNC_MAX_TICKETS)
    # Busca tudo de novo (com histórico e checagem de removidos), mesmo havendo um sync recente
    full: bool = False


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


def _aware(value: datetime | None) -> datetime | None:
    # SQLite devolve datetimes sem fuso; tudo é gravado em UTC
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _iso(value: datetime | None) -> str | None:
    # O navegador precisa saber que é UTC
    value = _aware(value)
    return value.isoformat() if value else None


def next_sync_at(conn: Connection) -> datetime | None:
    """Quando o sync automático roda de novo: um intervalo depois da última tentativa (ou da criação)."""
    if not conn.sync_interval_minutes:
        return None
    base = _aware(conn.last_sync_at) or _aware(conn.created_at) or utcnow()
    return base + timedelta(minutes=conn.sync_interval_minutes)


def serialize(conn: Connection, ticket_count: int, removed_count: int = 0) -> dict[str, Any]:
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
            "kind": conn.last_sync_kind,
            "removed": conn.last_sync_removed,
        }
    automatic = bool(conn.sync_interval_minutes) and scheduler_enabled()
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
        # Tickets apagados na ferramenta ou fora do filtro da conexão: ficam visíveis, fora das métricas
        "removed_count": removed_count,
        "last_sync": last_sync,
        "schedule": {
            "interval_minutes": conn.sync_interval_minutes,
            "scheduler_enabled": scheduler_enabled(),
            "next_run_at": _iso(next_sync_at(conn)) if automatic else None,
        },
        # O mapping ou o filtro mudou: o próximo sync é completo
        "needs_full_sync": bool(conn.needs_full_sync),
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


def _counts_query(db: Session):
    # count(coluna) ignora NULL: conta só os removidos
    return db.query(Issue.connection_id, func.count(Issue.id), func.count(Issue.removed_at_source_at))


def _serialize_one(db: Session, conn: Connection) -> dict[str, Any]:
    row = _counts_query(db).filter(Issue.connection_id == conn.id).group_by(Issue.connection_id).first()
    return serialize(conn, row[1] if row else 0, row[2] if row else 0)


def _record_sync(
    conn: Connection,
    status_: str,
    message: str,
    result: dict[str, Any] | None = None,
    kind: str | None = None,
    removed: int | None = None,
) -> None:
    conn.last_sync_at = utcnow()
    conn.last_sync_status = status_
    conn.last_sync_message = message[:500]
    conn.last_sync_total = result["synced_total"] if result else None
    conn.last_sync_created = result["created"] if result else None
    conn.last_sync_updated = result["updated"] if result else None
    conn.last_sync_with_history = result["with_history"] if result else None
    conn.last_sync_kind = kind
    conn.last_sync_removed = removed


@router.get("")
def list_connections(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    counts = {
        connection_id: (total, removed)
        for connection_id, total, removed in _counts_query(db)
        .filter(Issue.connection_id.isnot(None))
        .group_by(Issue.connection_id)
        .all()
    }
    connections = db.query(Connection).order_by(Connection.created_at.asc()).all()
    return [serialize(c, *counts.get(c.id, (0, 0))) for c in connections]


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
        sync_interval_minutes=req.sync_interval_minutes,
    )
    db.add(conn)
    db.commit()
    return serialize(conn, 0)


@router.get("/{connection_id}")
def get_connection(connection_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    conn = _get(db, connection_id)
    return _serialize_one(db, conn)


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
        new_config = _validated_config(connector, _merge_config(connector, saved, req.config))
        if new_config != saved:
            # Outro filtro (JQL, repositório, quadro...): só um sync completo sabe o que saiu
            conn.needs_full_sync = True
        conn.config_encrypted = encrypt_json(new_config)
    if req.mapping is not None:
        build_mapping(connector, req.mapping)
        if (req.mapping or None) != conn.mapping:
            # O incremental só reprocessa o que mudou na ferramenta; o mapping novo vale para todos
            conn.needs_full_sync = True
        conn.mapping = req.mapping or None
    if req.sync_interval_minutes is not None:
        conn.sync_interval_minutes = req.sync_interval_minutes
    db.commit()
    return _serialize_one(db, conn)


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

    started = claim_sync(db, conn.id, utcnow())
    db.refresh(conn)
    if started:
        req = req or ConnectionSyncRequest()
        background.add_task(run_sync, sessionmaker(bind=db.get_bind()), conn.id, req.max_results, req.full)
    return {"started": started, "connection": _serialize_one(db, conn)}


def claim_sync(db: Session, connection_id: str, now: datetime) -> bool:
    """
    Marca a conexão como sincronizando num UPDATE condicional: dois pedidos ao mesmo tempo
    (tela, agendador) não começam dois syncs. Um sync preso há mais de STALE_SYNC_AFTER é refeito.
    """
    claimed = (
        db.query(Connection)
        .filter(
            Connection.id == connection_id,
            or_(Connection.sync_started_at.is_(None), Connection.sync_started_at < now - STALE_SYNC_AFTER),
        )
        .update({Connection.sync_started_at: now}, synchronize_session=False)
    )
    db.commit()
    return bool(claimed)


def plan_sync(conn: Connection, now: datetime, force_full: bool = False) -> datetime | None:
    """
    None = sync completo; senão, a data a partir da qual buscar só o que mudou.
    Completo quando pedido, no primeiro sync, depois de mudar mapping/filtro e uma vez a cada 24h
    (o incremental não vê tickets apagados nem os que saíram do filtro).
    """
    cursor = _aware(conn.sync_cursor_at)
    last_full = _aware(conn.last_full_sync_at)
    if force_full or cursor is None or conn.needs_full_sync or last_full is None or last_full <= now - FULL_SYNC_EVERY:
        return None
    return cursor - INCREMENTAL_OVERLAP


def _mark_removed(db: Session, connection_id: str, seen_keys: set[str], at: datetime) -> int:
    """Tickets da conexão que o sync completo não trouxe: apagados na ferramenta ou fora do filtro."""
    active = (
        db.query(Issue.id, Issue.external_key)
        .filter(Issue.connection_id == connection_id, Issue.removed_at_source_at.is_(None))
        .all()
    )
    gone = [issue_id for issue_id, key in active if key not in seen_keys]
    for start in range(0, len(gone), REMOVAL_CHUNK):
        db.query(Issue).filter(Issue.id.in_(gone[start : start + REMOVAL_CHUNK])).update(
            {Issue.removed_at_source_at: at}, synchronize_session=False
        )
    return len(gone)


def _history_note(result: dict[str, Any]) -> str:
    if result["with_history"] >= result["synced_total"]:
        return ""
    return (
        f"; change history imported for {result['with_history']}, "
        "the rest have transitions rebuilt from their current status"
    )


def run_sync(
    session_factory: Callable[[], Session], connection_id: str, max_results: int, full: bool = False
) -> None:
    """
    Executa o sync (fora da requisição) e registra o resultado na conexão, dando certo ou não.
    Completo ou incremental conforme plan_sync; `full` força o completo.
    """
    db = session_factory()
    try:
        conn = db.get(Connection, connection_id)
        if conn is None:
            return
        # O próximo incremental busca o que mudou desde o início deste sync
        started_at = _aware(conn.sync_started_at) or utcnow()
        try:
            connector = resolve_connector(conn.provider)
            config = _config_for_use(conn, connector)
            mapping = build_mapping(connector, conn.mapping)
            updated_since = plan_sync(conn, started_at, force_full=full)
            is_full = updated_since is None
            with_history = is_full or connector.history_on_incremental
            raw_tickets = fetch_tickets(
                connector, config, mapping, max_results, history=with_history, updated_since=updated_since
            )
            seen_keys: set[str] = set()
            result = sync_tickets(connector, raw_tickets, mapping, db, connection_id=conn.id, seen_keys=seen_keys)
            # No limite: pode ter ficado ticket de fora, então ausência não prova remoção
            truncated = len(raw_tickets) >= max_results
            removed = None
            if is_full and raw_tickets and not truncated:
                removed = _mark_removed(db, conn.id, seen_keys, started_at)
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
            total = result["synced_total"]
            if is_full:
                message = f"Full sync: {total} tickets" + _history_note(result)
                if removed:
                    message += f"; {removed} no longer in {connector.label} or outside this connection's filter"
                if truncated:
                    message += f"; stopped at the limit of {max_results} tickets, so removals weren't checked"
                elif not raw_tickets:
                    message = (
                        f"Full sync: {connector.label} returned no tickets, so none were marked as removed. "
                        "Check the connection's filter."
                    )
                conn.last_full_sync_at = started_at
                conn.needs_full_sync = False
                conn.sync_cursor_at = started_at
            else:
                message = f"Synced {total} changed tickets" if total else "No changes since the last sync"
                if with_history:
                    message += _history_note(result)
                if truncated:
                    # Pode ter ficado mudança de fora: o próximo sync busca tudo
                    message += f"; reached the limit of {max_results} tickets, the next sync will be a full one"
                    conn.needs_full_sync = True
                else:
                    conn.sync_cursor_at = started_at
            _record_sync(conn, "ok", message, result, kind="full" if is_full else "incremental", removed=removed)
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
    return {"secret": secret, "connection": _serialize_one(db, conn)}


@router.delete("/{connection_id}/webhook")
def disable_webhook(connection_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    conn = _get(db, connection_id)
    conn.webhook_secret_encrypted = None
    db.commit()
    return _serialize_one(db, conn)
