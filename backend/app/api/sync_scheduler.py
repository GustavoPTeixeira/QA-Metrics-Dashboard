"""
Sync automático das conexões salvas.

Uma thread acorda a cada minuto, vê quais conexões passaram do intervalo e começa o sync delas
num pool pequeno (no máximo 2 ao mesmo tempo, para não estourar o limite de API das ferramentas).
Roda dentro do processo da API: com mais de um processo (uvicorn --workers), o claim impede syncs
duplicados, mas o startup de um processo marcaria como interrompidos os syncs do outro.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.connectors import SYNC_MAX_TICKETS
from app.api.connections import _saved_config, claim_sync, next_sync_at, run_sync
from app.api.deps import SessionLocal
from app.db.models import Connection, utcnow

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
MAX_PARALLEL_SYNCS = 2

Submit = Callable[..., Any]


def start_due_syncs(session_factory: Callable[[], Session], now: datetime, submit: Submit) -> list[str]:
    """Começa o sync das conexões vencidas; devolve os ids iniciados."""
    started: list[str] = []
    with session_factory() as db:
        if not inspect(db.get_bind()).has_table(Connection.__tablename__):
            return started
        candidates = (
            db.query(Connection)
            .filter(Connection.sync_interval_minutes > 0, Connection.sync_started_at.is_(None))
            .order_by(Connection.last_sync_at.asc())
            .all()
        )
        for conn in candidates:
            due_at = next_sync_at(conn)
            if due_at is None or due_at > now:
                continue
            # Sem a chave das credenciais o sync só falharia; a tela já avisa para regravar
            if _saved_config(conn) is None:
                continue
            if claim_sync(db, conn.id, now):
                submit(run_sync, session_factory, conn.id, SYNC_MAX_TICKETS)
                started.append(conn.id)
    return started


class SyncScheduler:
    def __init__(
        self,
        session_factory: Callable[[], Session] = SessionLocal,
        tick_seconds: float = TICK_SECONDS,
        max_workers: int = MAX_PARALLEL_SYNCS,
    ) -> None:
        self._session_factory = session_factory
        self._tick_seconds = tick_seconds
        self._max_workers = max_workers
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None

    def start(self) -> None:
        self._stop.clear()
        self._pool = ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="connection-sync")
        self._thread = threading.Thread(target=self._loop, name="sync-scheduler", daemon=True)
        self._thread.start()
        logger.info("Automatic sync scheduler started")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        if self._pool:
            # Syncs no meio ficam marcados como rodando; o próximo startup os marca como interrompidos
            self._pool.shutdown(wait=False, cancel_futures=True)

    def tick(self) -> list[str]:
        assert self._pool is not None
        pool = self._pool

        def submit(fn: Callable[..., Any], *args: Any) -> None:
            pool.submit(self._run, fn, *args)

        try:
            return start_due_syncs(self._session_factory, utcnow(), submit)
        except SQLAlchemyError:
            logger.exception("Automatic sync check failed")
            return []

    @staticmethod
    def _run(fn: Callable[..., Any], *args: Any) -> None:
        # O pool engole exceções; run_sync já registra os erros na conexão, isto pega o resto
        try:
            fn(*args)
        except Exception:
            logger.exception("Automatic sync crashed")

    def _loop(self) -> None:
        while not self._stop.wait(self._tick_seconds):
            self.tick()
