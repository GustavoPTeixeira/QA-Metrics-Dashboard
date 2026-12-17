"""Parte do sistema (V1, etapa 1): épico como origem, partes por conexão e herança do pai."""
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.api.ingest import upsert_issue
from app.api.metrics import get_dashboard_issues
from app.db.base import Base
from app.db.migrate import _alembic_config
from app.db.models import Connection, Issue, Module
from app.domain.enums import FoundIn, IssueStatus, Provider, Severity
from app.domain.schemas import IssueIngestPayload
from app.integrations.connectors.base import EpicRef, RawTicket
from app.integrations.connectors.mapping import ConnectorMapping, normalize

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for conn_id, name in (("conn-shop", "Shop team"), ("conn-pay", "Payments team")):
            session.add(Connection(id=conn_id, name=name, provider="jira", config_encrypted="x"))
        session.commit()
        yield session
    engine.dispose()


def _ticket(key, *, epic=None, parent=None, project="SHOP"):
    """Ticket do Jira normalizado com o épico como origem, como um sync ou webhook faria."""
    raw = RawTicket(
        provider=Provider.JIRA,
        external_key=key,
        title=f"Bug {key}",
        raw_status="Open",
        project=project,
        created_at=NOW,
        epic=EpicRef(*epic) if epic else None,
        parent_key=parent,
    )
    return normalize(raw, ConnectorMapping(module_source="epic"))


def _module_of(db, key) -> Module:
    issue = db.query(Issue).filter(Issue.external_key == key).one()
    return db.get(Module, issue.module_id)


def test_epic_is_only_accepted_as_part_of_the_system():
    assert ConnectorMapping(module_source="epic").module_source == "epic"
    with pytest.raises(ValueError):
        ConnectorMapping(severity_source="epic")
    with pytest.raises(ValueError):
        ConnectorMapping(module_source="components")  # falta o "field:"


def test_ticket_without_epic_goes_to_no_epic_and_keeps_its_parent():
    payload = _ticket("SHOP-2", parent="SHOP-7")
    assert payload.module_name == "No epic"
    assert payload.module_key is None
    assert payload.parent_key == "SHOP-7"
    # Com o épico resolvido, o pai não é necessário
    assert _ticket("SHOP-3", epic=("SHOP-12", "Checkout"), parent="SHOP-12").parent_key is None


def test_same_epic_name_in_two_connections_stays_apart(db):
    shop_epic = ("SHOP-12", "Checkout", "https://shop.atlassian.net/browse/SHOP-12")
    upsert_issue(db, _ticket("SHOP-1", epic=shop_epic), connection_id="conn-shop")
    upsert_issue(db, _ticket("PAY-1", epic=("PAY-4", "Checkout"), project="PAY"), connection_id="conn-pay")
    upsert_issue(db, _ticket("SHOP-5", epic=shop_epic), connection_id="conn-shop")

    shop, pay = _module_of(db, "SHOP-1"), _module_of(db, "PAY-1")
    assert shop.id != pay.id
    assert _module_of(db, "SHOP-5").id == shop.id
    assert (shop.connection_id, shop.source, shop.external_key, shop.owner_team) == (
        "conn-shop", "epic", "SHOP-12", "SHOP"
    )
    assert shop.source_url == "https://shop.atlassian.net/browse/SHOP-12"
    assert (pay.connection_id, pay.owner_team) == ("conn-pay", "PAY")


def test_renamed_epic_keeps_its_tickets(db):
    upsert_issue(db, _ticket("SHOP-1", epic=("SHOP-12", "Checkout")), connection_id="conn-shop")
    first_id = _module_of(db, "SHOP-1").id
    upsert_issue(db, _ticket("SHOP-1", epic=("SHOP-12", "Checkout v2")), connection_id="conn-shop")
    module = _module_of(db, "SHOP-1")
    assert (module.id, module.name) == (first_id, "Checkout v2")
    assert db.query(Module).filter(Module.connection_id == "conn-shop").count() == 1


def test_ticket_without_epic_inherits_from_its_parent(db):
    upsert_issue(db, _ticket("SHOP-1", epic=("SHOP-12", "Checkout")), connection_id="conn-shop")
    checkout_id = _module_of(db, "SHOP-1").id

    # Webhook de um bug cujo pai é o próprio épico
    upsert_issue(db, _ticket("SHOP-2", parent="SHOP-12"), connection_id="conn-shop")
    # Webhook de um sub-task cujo pai (SHOP-1) já está gravado
    upsert_issue(db, _ticket("SHOP-3", parent="SHOP-1"), connection_id="conn-shop")
    # Pai desconhecido: fica em "No epic" até o próximo sync
    upsert_issue(db, _ticket("SHOP-4", parent="SHOP-99"), connection_id="conn-shop")

    assert _module_of(db, "SHOP-2").id == checkout_id
    assert _module_of(db, "SHOP-3").id == checkout_id
    assert _module_of(db, "SHOP-4").name == "No epic"


def test_parent_from_another_connection_is_not_inherited(db):
    upsert_issue(db, _ticket("PAY-1", epic=("PAY-4", "Checkout"), project="PAY"), connection_id="conn-pay")
    upsert_issue(db, _ticket("SHOP-2", parent="PAY-1"), connection_id="conn-shop")
    module = _module_of(db, "SHOP-2")
    assert (module.name, module.connection_id) == ("No epic", "conn-shop")


def test_tickets_without_connection_keep_global_modules_by_name(db):
    legacy = Module(name="Checkout", owner_team="Payments")
    db.add(legacy)
    db.commit()
    manual = IssueIngestPayload(
        external_key="MANUAL-1",
        title="Manual bug",
        severity=Severity.HIGH,
        status=IssueStatus.OPEN,
        found_in=FoundIn.PROD,
        module_name="Checkout",
        created_at=NOW,
    )
    upsert_issue(db, manual)
    assert _module_of(db, "MANUAL-1").id == legacy.id

    # Uma conexão não reaproveita a parte do sistema global de mesmo nome
    upsert_issue(db, _ticket("SHOP-1", epic=("SHOP-12", "Checkout")), connection_id="conn-shop")
    assert _module_of(db, "SHOP-1").id != legacy.id


def test_board_links_the_part_of_the_system(db):
    shop_epic = ("SHOP-12", "Checkout", "https://shop.atlassian.net/browse/SHOP-12")
    upsert_issue(db, _ticket("SHOP-1", epic=shop_epic), connection_id="conn-shop")
    upsert_issue(db, _ticket("SHOP-2"), connection_id="conn-shop")

    rows = {r["external_key"]: r for r in get_dashboard_issues(limit=25, db=db)}
    assert (rows["SHOP-1"]["module_name"], rows["SHOP-1"]["module_url"]) == ("Checkout", shop_epic[2])
    assert (rows["SHOP-2"]["module_name"], rows["SHOP-2"]["module_url"]) == ("No epic", None)


def test_migration_marks_connections_for_a_full_sync(tmp_path):
    url = f"sqlite:///{(tmp_path / 'qa.db').as_posix()}"
    cfg = _alembic_config(url)
    command.upgrade(cfg, "d5a9b3c7e2f1")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO connections (id, name, provider, config_encrypted, created_at, updated_at) "
                "VALUES ('c1', 'Shop', 'jira', 'x', '2026-12-16 12:00:00', '2026-12-16 12:00:00')"
            ))
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            # O épico virou a origem padrão: o próximo sync reclassifica todos os tickets
            assert conn.execute(text("SELECT needs_full_sync FROM connections WHERE id = 'c1'")).scalar_one()
        columns = {c["name"] for c in inspect(engine).get_columns("modules")}
        assert {"connection_id", "source", "external_key", "source_url"} <= columns
    finally:
        engine.dispose()