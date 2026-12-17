"""Novo vs recorrente (V1, etapa 2): marcas de repetição que o time põe na ferramenta."""
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.api.ingest import upsert_issue
from app.db.base import Base
from app.db.migrate import _alembic_config
from app.db.models import Issue
from app.domain.enums import Provider
from app.integrations.connectors.base import RawTicket, TicketLink
from app.integrations.connectors.mapping import ConnectorMapping, normalize

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _raw(key="SHOP-9", labels=(), links=None):
    """Ticket do Jira como um sync (com links) ou um webhook (links=None) traria."""
    return RawTicket(
        provider=Provider.JIRA,
        external_key=key,
        title=f"Bug {key}",
        raw_status="Open",
        labels=list(labels),
        created_at=NOW,
        links=links,
    )


def test_recurring_label_and_duplicate_links_follow_the_mapping():
    links = [
        TicketLink("Duplicate", "SHOP-1", is_copy=True),
        TicketLink("Relates", "SHOP-2", is_copy=True),
        TicketLink("duplicate", "SHOP-3", is_copy=False),
    ]
    payload = normalize(_raw(labels=["Bug", "Recurring"], links=links), ConnectorMapping())
    assert payload.recurring_label == "Recurring"
    assert [(link.key, link.is_copy) for link in payload.duplicate_links] == [("SHOP-1", True), ("SHOP-3", False)]

    # Cada conexão escolhe a própria label e os tipos de link
    team = ConnectorMapping().merged({"recurring_labels": ["reincidente"], "duplicate_link_types": ["Relates"]})
    payload = normalize(_raw(labels=["Recurring", "reincidente"], links=links), team)
    assert payload.recurring_label == "reincidente"
    assert [link.key for link in payload.duplicate_links] == ["SHOP-2"]

    # Sem label e sem links na resposta da ferramenta
    payload = normalize(_raw(labels=["Bug"]), ConnectorMapping())
    assert (payload.recurring_label, payload.duplicate_links) == (None, None)


def test_links_are_kept_when_the_tool_does_not_send_them(db):
    mapping = ConnectorMapping()
    upsert_issue(db, normalize(_raw(labels=["recurring"], links=[TicketLink("Duplicate", "SHOP-1", True)]), mapping))
    issue = db.query(Issue).filter(Issue.external_key == "SHOP-9").one()
    assert issue.recurring_label == "recurring"
    assert issue.duplicate_links == [{"key": "SHOP-1", "is_copy": True}]

    # Webhook sem os links: ficam os do último sync; a label sai porque o time tirou
    upsert_issue(db, normalize(_raw(), mapping))
    db.refresh(issue)
    assert issue.recurring_label is None
    assert issue.duplicate_links == [{"key": "SHOP-1", "is_copy": True}]

    # A ferramenta mandou a lista vazia: o link foi removido lá
    upsert_issue(db, normalize(_raw(links=[]), mapping))
    db.refresh(issue)
    assert issue.duplicate_links == []


def test_migration_adds_the_marks_and_asks_for_a_full_sync(tmp_path):
    url = f"sqlite:///{(tmp_path / 'qa.db').as_posix()}"
    cfg = _alembic_config(url)
    command.upgrade(cfg, "e6b1c4d8a2f3")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO connections (id, name, provider, config_encrypted, needs_full_sync, "
                "created_at, updated_at) "
                "VALUES ('c1', 'Shop', 'jira', 'x', 0, '2026-12-17 12:00:00', '2026-12-17 12:00:00')"
            ))
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            # Os tickets já gravados não têm as marcas: o próximo sync traz tudo
            assert conn.execute(text("SELECT needs_full_sync FROM connections WHERE id = 'c1'")).scalar_one()
        columns = {c["name"] for c in inspect(engine).get_columns("issues")}
        assert {"recurring_label", "duplicate_links"} <= columns
    finally:
        engine.dispose()
