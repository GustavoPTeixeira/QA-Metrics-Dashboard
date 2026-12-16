from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field

from app.domain.enums import FoundIn, IssueStatus, IssueType, Provider, Severity, TestStatus


class TestAttemptPayload(BaseModel):
    attempt_no: int = Field(ge=1, description="Número da tentativa (1, 2, 3...)")
    status: TestStatus
    duration_ms: int = Field(ge=0)
    error_message: str | None = None


class TestCasePayload(BaseModel):
    scenario_title: str
    class_or_feature: str
    module_name: str
    status: TestStatus
    duration_ms: int = Field(ge=0)
    error_message: str | None = None
    stack_trace: str | None = None
    attempts: list[TestAttemptPayload] = Field(default_factory=list)


class TestRunIngestPayload(BaseModel):
    suite_name: str
    git_commit_sha: str
    environment: str = "ci"
    executed_at: datetime
    test_cases: list[TestCasePayload]


class StatusEntry(BaseModel):
    """Entrada num status canônico, com a data real registrada pela ferramenta."""

    status: IssueStatus
    at: datetime
    actor: str | None = None


class IssueIngestPayload(BaseModel):
    external_key: str
    title: str
    severity: Severity
    status: IssueStatus
    found_in: FoundIn
    module_name: str
    actor: str = "system"
    release_version: str | None = None
    linked_commit_sha: str | None = None
    created_at: datetime | None = None
    resolved_at: datetime | None = None
    closed_at: datetime | None = None
    # Contexto da ferramenta de origem; os defaults mantêm compatível quem já usa o contrato
    provider: Provider = Provider.MANUAL
    project: str | None = None
    issue_type: IssueType = IssueType.BUG
    assignee: str | None = None
    raw_status: str | None = None
    source_url: str | None = None
    labels: list[str] = Field(default_factory=list)
    # Histórico completo de status vindo da ferramenta, em ordem. Quando presente, substitui
    # as transições gravadas (a ferramenta é a fonte da verdade); ausente, elas são reconstruídas.
    history: list[StatusEntry] | None = None

