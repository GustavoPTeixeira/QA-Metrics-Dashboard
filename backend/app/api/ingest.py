import os
import secrets
from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.db.models import (
    Issue,
    IssueTransition,
    Module,
    TestAttempt,
    TestCase,
    TestRun,
    compute_scenario_id,
    utcnow,
)
from app.domain.enums import IssueStatus, TestStatus
from app.domain.schemas import IssueIngestPayload, TestRunIngestPayload

router = APIRouter(prefix="/ingest", tags=["Ingestion"])

API_KEY_ENV = os.getenv("INGEST_API_KEY", "qa-secret-token")


def verify_api_key(
    x_api_key: str = Header(..., description="API Key de autenticação da ingestão")
) -> str:
    if not secrets.compare_digest(x_api_key, API_KEY_ENV):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API Key",
        )
    return x_api_key


@router.post("/test-run", status_code=status.HTTP_201_CREATED)
def ingest_test_run(
    payload: TestRunIngestPayload,
    response: Response,
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    existing_run = (
        db.query(TestRun)
        .filter(
            TestRun.suite_name == payload.suite_name,
            TestRun.git_commit_sha == payload.git_commit_sha,
            TestRun.executed_at == payload.executed_at,
        )
        .first()
    )

    if existing_run:
        response.status_code = status.HTTP_200_OK
        return {
            "status": "already_ingested",
            "test_run_id": existing_run.id,
            "message": "Test run execution already processed.",
        }

    passed_count = sum(
        1 for tc in payload.test_cases if tc.status == TestStatus.PASSED
    )
    failed_count = sum(
        1 for tc in payload.test_cases if tc.status == TestStatus.FAILED
    )
    skipped_count = sum(
        1 for tc in payload.test_cases if tc.status == TestStatus.SKIPPED
    )
    total_duration_ms = sum(tc.duration_ms for tc in payload.test_cases)

    test_run = TestRun(
        suite_name=payload.suite_name,
        git_commit_sha=payload.git_commit_sha,
        environment=payload.environment,
        total_count=len(payload.test_cases),
        passed_count=passed_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
        duration_ms=total_duration_ms,
        executed_at=payload.executed_at,
    )
    db.add(test_run)
    db.flush()

    modules_cache: dict[str, Module] = {
        m.name: m for m in db.query(Module).all()
    }

    for tc in payload.test_cases:
        module = modules_cache.get(tc.module_name)
        if not module:
            module = Module(name=tc.module_name, owner_team="Core Squad")
            db.add(module)
            db.flush()
            modules_cache[tc.module_name] = module

        scenario_id = compute_scenario_id(
            suite_name=payload.suite_name,
            class_or_feature=tc.class_or_feature,
            scenario_title=tc.scenario_title,
        )

        retry_count = max(0, len(tc.attempts) - 1)
        has_failed_attempt = any(
            a.status == TestStatus.FAILED for a in tc.attempts
        )
        is_flaky = (tc.status == TestStatus.PASSED and has_failed_attempt) or (
            tc.status == TestStatus.PASSED and retry_count > 0
        )

        test_case = TestCase(
            test_run_id=test_run.id,
            scenario_id=scenario_id,
            scenario_title=tc.scenario_title,
            module_id=module.id,
            status=tc.status,
            duration_ms=tc.duration_ms,
            error_message=tc.error_message,
            stack_trace=tc.stack_trace,
            is_flaky=is_flaky,
            retry_count=retry_count,
        )
        db.add(test_case)
        db.flush()

        for att in tc.attempts:
            attempt = TestAttempt(
                test_case_id=test_case.id,
                attempt_no=att.attempt_no,
                status=att.status,
                duration_ms=att.duration_ms,
                error_message=att.error_message,
            )
            db.add(attempt)

    db.commit()

    return {
        "status": "ingested",
        "test_run_id": test_run.id,
        "total_cases": len(payload.test_cases),
    }


@router.post("/issue", status_code=status.HTTP_201_CREATED)
def ingest_issue(
    payload: IssueIngestPayload,
    response: Response,
    db: Session = Depends(get_db),
    _: str = Depends(verify_api_key),
) -> dict[str, Any]:
    result = upsert_issue(db, payload)
    if result["status"] == "updated":
        response.status_code = status.HTTP_200_OK
    return result

def _resolve_module(db: Session, payload: IssueIngestPayload, connection_id: str | None) -> Module:
    """
    Parte do sistema do ticket.

    Cada conexão tem as suas: o épico é achado pela chave (e renomeado se mudou na
    ferramenta); as outras origens, pelo nome. Sem épico resolvido (ex.: webhook de um
    sub-task), o ticket herda a do pai já gravado. Ingestão manual e webhooks antigos
    continuam com partes do sistema globais, achadas pelo nome.
    """
    name = payload.module_name[:100]
    if not connection_id:
        module = (
            db.query(Module)
            .filter(Module.connection_id.is_(None), Module.name == name)
            .first()
        )
        if module is None:
            module = Module(name=name, owner_team="Core Squad")
            db.add(module)
            db.flush()
        return module

    scoped = db.query(Module).filter(Module.connection_id == connection_id)
    if payload.parent_key and not payload.module_key:
        # O pai é o próprio épico, ou um ticket já gravado: herda a parte do sistema dele
        inherited = scoped.filter(Module.external_key == payload.parent_key).first()
        if inherited is None:
            parent = (
                db.query(Issue)
                .filter(Issue.external_key == payload.parent_key, Issue.connection_id == connection_id)
                .first()
            )
            inherited = db.get(Module, parent.module_id) if parent else None
        if inherited is not None:
            return inherited

    if payload.module_key:
        module = scoped.filter(Module.external_key == payload.module_key).first()
    else:
        module = scoped.filter(
            Module.external_key.is_(None),
            Module.source == payload.module_source,
            Module.name == name,
        ).first()

    if module is None:
        module = Module(
            name=name,
            owner_team=(payload.project or "Core Squad")[:100],
            connection_id=connection_id,
            source=payload.module_source,
            external_key=payload.module_key,
            source_url=payload.module_url,
        )
        db.add(module)
        db.flush()
    elif payload.module_key and (module.name != name or module.source_url != payload.module_url):
        # Épico renomeado (ou com link novo) na ferramenta
        module.name = name
        module.source_url = payload.module_url
    return module

def upsert_issue(
    db: Session, payload: IssueIngestPayload, connection_id: str | None = None
) -> dict[str, Any]:
    """Cria ou atualiza o ticket e registra as transições de status. Usado pela API e pelos syncs."""
    module = _resolve_module(db, payload, connection_id)


    issue = (
        db.query(Issue)
        .filter(Issue.external_key == payload.external_key)
        .first()
    )

    now = utcnow()
    if issue:
        old_status = issue.status
        issue.title = payload.title
        issue.severity = payload.severity
        issue.status = payload.status
        issue.found_in = payload.found_in
        issue.release_version = payload.release_version
        issue.linked_commit_sha = payload.linked_commit_sha
        issue.module_id = module.id
        _apply_source_context(issue, payload)
        if connection_id:
            issue.connection_id = connection_id

        status_changed = old_status != payload.status
        if payload.history:
            # Histórico da ferramenta é a fonte da verdade, inclusive para as datas
            issue.created_at = payload.created_at or issue.created_at
            issue.resolved_at = payload.resolved_at
            issue.closed_at = payload.closed_at
            _replace_transitions(db, issue, payload)
            db.commit()
            return {"status": "updated", "issue_id": issue.id, "status_changed": status_changed}

        if payload.status == IssueStatus.RESOLVED and not issue.resolved_at:
            issue.resolved_at = payload.resolved_at or now
        if payload.status == IssueStatus.CLOSED and payload.resolved_at and not issue.resolved_at:
            issue.resolved_at = payload.resolved_at
        if payload.status == IssueStatus.CLOSED and not issue.closed_at:
            issue.closed_at = payload.closed_at or now

        if status_changed:
            for from_status, to_status, transitioned_at in _update_transitions(old_status, payload, now):
                db.add(
                    IssueTransition(
                        issue_id=issue.id,
                        from_status=from_status,
                        to_status=to_status,
                        transitioned_at=transitioned_at,
                        actor=payload.actor,
                    )
                )

        db.commit()
        return {"status": "updated", "issue_id": issue.id, "status_changed": status_changed}

    issue = Issue(
        external_key=payload.external_key,
        title=payload.title,
        severity=payload.severity,
        status=payload.status,
        found_in=payload.found_in,
        module_id=module.id,
        release_version=payload.release_version,
        linked_commit_sha=payload.linked_commit_sha,
        created_at=payload.created_at or now,
        resolved_at=payload.resolved_at,
        closed_at=payload.closed_at,
        connection_id=connection_id,
    )
    _apply_source_context(issue, payload)
    db.add(issue)
    db.flush()

    if payload.history:
        _replace_transitions(db, issue, payload)
    else:
        for from_status, to_status, transitioned_at in _initial_lifecycle(payload, now):
            db.add(
                IssueTransition(
                    issue_id=issue.id,
                    from_status=from_status,
                    to_status=to_status,
                    transitioned_at=transitioned_at,
                    actor=payload.actor,
                )
            )
    db.commit()

    return {"status": "created", "issue_id": issue.id, "status_changed": True}


def _apply_source_context(issue: Issue, payload: IssueIngestPayload) -> None:
    """Copia os dados da ferramenta de origem (provider, projeto, tipo, responsável, link...)."""
    issue.provider = payload.provider.value
    issue.project = payload.project
    issue.issue_type = payload.issue_type.value
    issue.assignee = payload.assignee
    issue.raw_status = payload.raw_status
    issue.source_url = payload.source_url
    issue.labels = payload.labels
    issue.recurring_label = payload.recurring_label[:100] if payload.recurring_label else None
    if payload.duplicate_links is not None:
        # Sem links no payload (ex.: webhook), ficam os do último sync
        issue.duplicate_links = [link.model_dump() for link in payload.duplicate_links]
    # A ferramenta mandou o ticket: ele existe lá (de novo, se tinha sido marcado como removido)
    issue.removed_at_source_at = None


def _as_utc(value: datetime) -> datetime:
    # SQLite devolve datetimes sem fuso; tudo é gravado em UTC
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _replace_transitions(db: Session, issue: Issue, payload: IssueIngestPayload) -> None:
    """Troca as transições gravadas pelo histórico da ferramenta; não reescreve se nada mudou."""
    wanted = []
    previous = None
    for entry in payload.history or []:
        wanted.append((previous, entry.status, _as_utc(entry.at), (entry.actor or payload.actor)[:100]))
        previous = entry.status

    existing = (
        db.query(IssueTransition)
        .filter(IssueTransition.issue_id == issue.id)
        .all()
    )
    current = [(t.from_status, t.to_status, _as_utc(t.transitioned_at), t.actor) for t in existing]
    # Transições no mesmo instante (ex.: Resolved e Closed juntos) não têm ordem garantida no banco
    key = lambda t: (t[2], str(t[0]), str(t[1]), t[3])  # noqa: E731
    if sorted(current, key=key) == sorted(wanted, key=key):
        return
    for transition in existing:
        db.delete(transition)
    db.flush()
    for from_status, to_status, transitioned_at, actor in wanted:
        db.add(
            IssueTransition(
                issue_id=issue.id,
                from_status=from_status,
                to_status=to_status,
                transitioned_at=transitioned_at,
                actor=actor,
            )
        )


def _update_transitions(
    old_status: IssueStatus, payload: IssueIngestPayload, now: datetime
) -> list[tuple[IssueStatus, IssueStatus, datetime]]:
    """
    Transições de um ticket que mudou de status. Usa o timestamp real do provedor quando
    disponível, para não distorcer o MTTR. Um salto direto Open/In Progress -> Closed com
    data de resolução registra o Resolved antes, senão a correção sumiria do MTTR.
    """
    unresolved = (IssueStatus.OPEN, IssueStatus.IN_PROGRESS)
    if payload.status == IssueStatus.CLOSED and old_status in unresolved and payload.resolved_at:
        return [
            (old_status, IssueStatus.RESOLVED, payload.resolved_at),
            (IssueStatus.RESOLVED, IssueStatus.CLOSED, payload.closed_at or payload.resolved_at),
        ]
    transitioned_at = now
    if payload.status == IssueStatus.RESOLVED and payload.resolved_at:
        transitioned_at = payload.resolved_at
    elif payload.status == IssueStatus.CLOSED and payload.closed_at:
        transitioned_at = payload.closed_at
    return [(old_status, payload.status, transitioned_at)]


def _initial_lifecycle(
    payload: IssueIngestPayload, now: datetime
) -> list[tuple[IssueStatus | None, IssueStatus, datetime]]:
    """
    Reconstrói o histórico de transições de um ticket que já chega resolvido/fechado
    (ex.: sync de board). Sem isso, o ticket teria uma única transição None -> RESOLVED
    em created_at e entraria no MTTR com 0h.
    """
    created_at = payload.created_at or now
    if payload.status not in (IssueStatus.RESOLVED, IssueStatus.CLOSED):
        return [(None, payload.status, created_at)]

    steps: list[tuple[IssueStatus | None, IssueStatus, datetime]] = [
        (None, IssueStatus.OPEN, created_at)
    ]
    last = IssueStatus.OPEN
    if payload.resolved_at:
        steps.append((last, IssueStatus.RESOLVED, payload.resolved_at))
        last = IssueStatus.RESOLVED
    if payload.status == IssueStatus.CLOSED:
        steps.append((last, IssueStatus.CLOSED, payload.closed_at or payload.resolved_at or now))
    elif last != IssueStatus.RESOLVED:
        steps.append((last, IssueStatus.RESOLVED, now))
    return steps