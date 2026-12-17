import hashlib
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Enum, ForeignKey, String, Text, Integer, UniqueConstraint
from sqlalchemy import false as sa_false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.enums import FoundIn, IssueStatus, Severity, TestStatus

def new_uuid() -> str:
    return str(uuid.uuid4())

def utcnow() -> datetime:
    return datetime.now(timezone.utc)

def compute_scenario_id(suite_name: str, class_or_feature: str, scenario_title: str) -> str:
    raw = f"{suite_name}|{class_or_feature}|{scenario_title}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

class Module(Base):
    """Parte do sistema: épico, componente, Area Path ou label, conforme o mapping da conexão."""
    __tablename__ = "modules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(100))
    owner_team: Mapped[str] = mapped_column(String(100))
    parent_module_id: Mapped[str | None] = mapped_column(ForeignKey("modules.id"))
    # Conexão dona desta parte do sistema; None = ingestão manual ou webhooks antigos
    connection_id: Mapped[str | None] = mapped_column(
        ForeignKey("connections.id", ondelete="SET NULL"), index=True
    )
    # De onde veio: "epic", "labels" ou "field:<nome>" (a origem configurada no mapping)
    source: Mapped[str | None] = mapped_column(String(100))
    # Chave do épico na ferramenta (ex.: SHOP-12): acha o épico mesmo depois de renomeado
    external_key: Mapped[str | None] = mapped_column(String(100))
    # Link para o épico na ferramenta
    source_url: Mapped[str | None] = mapped_column(String(1000))

class Connection(Base):
    """Conexão salva com uma ferramenta (M2): credenciais cifradas + mapping do time."""
    __tablename__ = "connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(30))
    # Config completa (inclui tokens) cifrada com app.security; nunca volta para a API
    config_encrypted: Mapped[str] = mapped_column(Text)
    # Override do time sobre o mapping padrão do conector (só o que mudou)
    mapping: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_status: Mapped[str | None] = mapped_column(String(20))  # "ok" | "error"
    last_sync_message: Mapped[str | None] = mapped_column(String(500))
    last_sync_total: Mapped[int | None] = mapped_column(Integer)
    last_sync_created: Mapped[int | None] = mapped_column(Integer)
    last_sync_updated: Mapped[int | None] = mapped_column(Integer)
    # Tickets do último sync que vieram com o histórico real de status
    last_sync_with_history: Mapped[int | None] = mapped_column(Integer)
    # Preenchido enquanto um sync roda em segundo plano
    sync_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # "full" (tudo, com histórico e checagem de removidos) ou "incremental" (só o que mudou)
    last_sync_kind: Mapped[str | None] = mapped_column(String(20))
    # Tickets marcados como removidos na ferramenta pelo último sync completo
    last_sync_removed: Mapped[int | None] = mapped_column(Integer)

    # Sync automático: intervalo em minutos (0 = desligado)
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    # Início do último sync que deu certo: o incremental busca o que mudou desde então
    sync_cursor_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_full_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Mapping mudou: o próximo sync precisa ser completo para reaplicar em todos os tickets
    needs_full_sync: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())

    # Segredo do webhook desta conexão (cifrado): valida a assinatura de cada chamada da ferramenta
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    last_webhook_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class Issue(Base):
    __tablename__ = "issues"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    external_key: Mapped[str] = mapped_column(String(100), unique=True) 
    title: Mapped[str] = mapped_column(String(500))

    severity: Mapped[Severity] = mapped_column(Enum(Severity))
    status: Mapped[IssueStatus] = mapped_column(Enum(IssueStatus))
    found_in: Mapped[FoundIn] = mapped_column(Enum(FoundIn))

    module_id: Mapped[str] = mapped_column(ForeignKey("modules.id"))

    release_version: Mapped[str | None] = mapped_column(String(50))
    linked_commit_sha: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Contexto da ferramenta de origem (M1). Provider e tipo ficam como texto para
    # aceitar novas ferramentas sem migração de enum.
    provider: Mapped[str] = mapped_column(String(30), default="manual", server_default="manual")
    project: Mapped[str | None] = mapped_column(String(200), index=True)
    issue_type: Mapped[str] = mapped_column(String(20), default="Bug", server_default="Bug", index=True)
    assignee: Mapped[str | None] = mapped_column(String(200))
    raw_status: Mapped[str | None] = mapped_column(String(100))
    source_url: Mapped[str | None] = mapped_column(String(1000))
    labels: Mapped[list[str] | None] = mapped_column(JSON)
    # Conexão que trouxe o ticket (None para webhooks e ingestão manual)
    connection_id: Mapped[str | None] = mapped_column(
        ForeignKey("connections.id", ondelete="SET NULL"), index=True
    )
    # Apagado na ferramenta ou fora do filtro da conexão: continua visível, mas sai das métricas
    removed_at_source_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Repetido (V1, etapa 2): label do time que marcou o ticket como repetição de um problema anterior
    recurring_label: Mapped[str | None] = mapped_column(String(100))
    # Links de duplicata com outros tickets da ferramenta: [{"key": "SHOP-12", "is_copy": true}]
    duplicate_links: Mapped[list[dict] | None] = mapped_column(JSON)

class IssueTransition(Base):
    __tablename__ = "issue_transitions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    issue_id: Mapped[str] = mapped_column(ForeignKey("issues.id"))
    from_status: Mapped[IssueStatus | None] = mapped_column(Enum(IssueStatus))
    to_status: Mapped[IssueStatus] = mapped_column(Enum(IssueStatus))
    transitioned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(100))

class TestRun(Base):
    __tablename__ = "test_runs"
    __test__ = False  # Evita que o pytest ache que esta classe é um teste!
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    suite_name: Mapped[str] = mapped_column(String(200))
    git_commit_sha: Mapped[str] = mapped_column(String(40))
    environment: Mapped[str] = mapped_column(String(50))
    total_count: Mapped[int] = mapped_column(Integer)
    passed_count: Mapped[int] = mapped_column(Integer)
    failed_count: Mapped[int] = mapped_column(Integer)
    skipped_count: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint(
            "suite_name",
            "git_commit_sha",
            "executed_at",
            name="uq_test_run_idempotency",
        ),
    )

class TestCase(Base):
    __tablename__ = "test_cases"
    __test__ = False  # Evita confusão no pytest
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    test_run_id: Mapped[str] = mapped_column(ForeignKey("test_runs.id"))
    scenario_id: Mapped[str] = mapped_column(String(64), index=True)
    scenario_title: Mapped[str] = mapped_column(String(500))
    module_id: Mapped[str] = mapped_column(ForeignKey("modules.id"))
    status: Mapped[TestStatus] = mapped_column(Enum(TestStatus))
    duration_ms: Mapped[int] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(Text)
    stack_trace: Mapped[str | None] = mapped_column(Text)
    is_flaky: Mapped[bool] = mapped_column(Boolean, default=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
class TestAttempt(Base):
    __tablename__ = "test_attempts"
    __test__ = False  # Evita confusão no pytest
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    test_case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id"))
    attempt_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[TestStatus] = mapped_column(Enum(TestStatus))
    duration_ms: Mapped[int] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(Text)
class ScenarioAlias(Base):
    __tablename__ = "scenario_aliases"
    old_scenario_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    new_scenario_id: Mapped[str] = mapped_column(String(64), index=True)
    renamed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))