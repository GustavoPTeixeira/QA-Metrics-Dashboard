"""
Aplica as migrations do Alembic no banco configurado.

Uso: python -m app.db.migrate   (o Docker e o seed CLI chamam antes de subir a API)

Bancos criados pelo antigo create_all não têm a tabela alembic_version: aqui eles
são marcados na revisão equivalente ao schema que já têm, e então atualizados.
"""
import logging
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]

# Revisões que um banco criado por create_all pode ter, da mais nova para a mais antiga
_LEGACY_FINGERPRINTS = [
    ("f3a8c2e5b9d1", lambda tables, cols: "duplicate_links" in cols["issues"]),
    ("e6b1c4d8a2f3", lambda tables, cols: "source" in cols.get("modules", set())),
    ("d5a9b3c7e2f1", lambda tables, cols: "removed_at_source_at" in cols["issues"]),
    ("c4f8e1a2d3b5", lambda tables, cols: "webhook_secret_encrypted" in cols.get("connections", set())),
    ("b7e4d2a9c1f0", lambda tables, cols: "connections" in tables),
    ("a1f3c9e2b7d4", lambda tables, cols: "provider" in cols["issues"]),
    ("56e557bd7a6d", lambda tables, cols: True),
]


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    # Não reconfigura o logging da aplicação (fileConfig desligaria os loggers do uvicorn)
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_database(database_url: str) -> None:
    cfg = _alembic_config(database_url)
    engine = create_engine(database_url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        if "issues" in tables and "alembic_version" not in tables:
            cols = {
                table: {c["name"] for c in inspector.get_columns(table)}
                for table in ("issues", "connections", "modules")
                if table in tables
            }
            revision = next(rev for rev, matches in _LEGACY_FINGERPRINTS if matches(tables, cols))
            logger.warning("Database has no migration history; marking it at %s before upgrading.", revision)
            command.stamp(cfg, revision)
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    url = os.getenv("DATABASE_URL", "sqlite:///qa_metrics.db")
    upgrade_database(url)
    print(f"Database is up to date: {url}")
