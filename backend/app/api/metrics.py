from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.db.models import Issue, Module
from app.domain.enums import IssueType, Provider, Severity
from app.metrics.defects import (
    calculate_escape_rate,
    calculate_mttr_and_sla,
    calculate_open_defect_age,
    calculate_reopen_rate,
)
from app.metrics.recurrence import Period, RecurrenceFilters, recurrence_summary, recurrence_tickets
from app.metrics.risk import calculate_severity_module_heatmap
from app.metrics.tests import (
    calculate_test_pass_and_flaky_rates,
    get_quarantine_recommendations,
)

router = APIRouter(prefix="/metrics", tags=["Metrics"])

# Novo vs recorrente: período padrão (dias até hoje, incluído) e o maior aceito
DEFAULT_PERIOD_DAYS = 30
MAX_PERIOD_DAYS = 366


@router.get("/kpis")
def get_dashboard_kpis(
    window_days: int = Query(60, ge=1, le=365, description="Janela de análise histórica em dias"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    reopen = calculate_reopen_rate(db, window_days=window_days)
    mttr = calculate_mttr_and_sla(db, window_days=window_days)
    test_rates = calculate_test_pass_and_flaky_rates(db, window_days=window_days)
    quarantine = get_quarantine_recommendations(db, window_days=window_days)
    escape = calculate_escape_rate(db, window_days=window_days)
    open_age = calculate_open_defect_age(db)

    return {
        "window_days": window_days,
        "kpis": {
            "mttr": {
                "sev1_hours": mttr.mttr_first_resolution_hours.get(Severity.CRITICAL, 0.0),
                "sev2_hours": mttr.mttr_first_resolution_hours.get(Severity.HIGH, 0.0),
                "sev1_breaches": mttr.sla_breaches.get(Severity.CRITICAL, 0),
                "sev2_breaches": mttr.sla_breaches.get(Severity.HIGH, 0),
            },
            "reopen_rate": {
                "rate_pct": reopen.reopen_rate,
                "reopened_count": reopen.reopened_count,
                "resolved_count": reopen.resolved_count,
            },
            "test_pass_rate": {
                "final_pass_rate_pct": test_rates.final_pass_rate,
                "first_attempt_pass_rate_pct": test_rates.first_attempt_pass_rate,
                "total_executed_tests": test_rates.total_executed,
            },
            "flakiness": {
                "execution_flaky_rate_pct": test_rates.flaky_rate,
                "flaky_executions_count": test_rates.flaky_count,
                "quarantine_candidates_count": len(quarantine),
            },
            "escape_rate": {
                "rate_pct": escape.escape_rate,
                "escaped_count": escape.escaped_defects,
                "total_defects": escape.total_defects,
            },
            "open_defects": {
                "total_open": open_age.total_open_defects,
            },
        },
    }


@router.get("/heatmap")
def get_dashboard_heatmap(
    window_days: int = Query(60, ge=1, le=365, description="Janela de análise histórica em dias"),
    db: Session = Depends(get_db),
):
    heatmap = calculate_severity_module_heatmap(db, window_days=window_days)
    return {
        "modules": heatmap.modules,
        "severities": heatmap.severities,
        "matrix": heatmap.matrix,
    }


@router.get("/quarantine")
def get_dashboard_quarantine(
    window_days: int = Query(60, ge=1, le=365, description="Janela de análise histórica em dias"),
    min_flakiness_pct: float = Query(10.0, description="Limiar mínimo de instabilidade %"),
    min_runs: int = Query(10, description="Mínimo de execuções para recomendação"),
    db: Session = Depends(get_db),
):
    recommendations = get_quarantine_recommendations(
        db,
        window_days=window_days,
        min_flakiness_pct=min_flakiness_pct,
        min_runs=min_runs,
    )
    return [
        {
            "scenario_id": r.scenario_id,
            "scenario_title": r.scenario_title,
            "total_runs": r.total_runs,
            "flaky_runs": r.flaky_runs,
            "flakiness_pct": r.flakiness_pct,
            "module_name": r.module_name,
            "owner_team": r.owner_team,
        }
        for r in recommendations
    ]


@router.get("/issues")
def get_dashboard_issues(
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        db.query(Issue, Module.name, Module.source_url)
        .join(Module, Issue.module_id == Module.id)
        .order_by(Issue.created_at.desc())
        .limit(limit)
        .all()
    )

    result = []
    for issue, module_name, module_url in rows:
        # Provider vem do dado gravado; antes era adivinhado pelo prefixo da chave
        try:
            provider = Provider(issue.provider).display_name
        except ValueError:
            provider = issue.provider

        result.append(
            {
                "id": issue.id,
                "external_key": issue.external_key,
                "title": issue.title,
                "severity": issue.severity.value,
                "status": issue.status.value,
                "found_in": issue.found_in.value,
                "module_name": module_name,
                # Link da parte do sistema na ferramenta (ex.: o épico), quando houver
                "module_url": module_url,
                "provider": provider,
                "project": issue.project,
                "issue_type": issue.issue_type,
                "assignee": issue.assignee,
                "raw_status": issue.raw_status,
                "source_url": issue.source_url,
                "labels": issue.labels or [],
                "created_at": issue.created_at.isoformat(),
                # Apagado na ferramenta ou fora do filtro da conexão: continua visível, fora das métricas
                "removed_at_source": issue.removed_at_source_at is not None,
            }
        )
    return result

def recurrence_scope(
    first: date | None = Query(None, alias="from", description="Primeiro dia (padrão: 30 dias até hoje)"),
    last: date | None = Query(None, alias="to", description="Último dia, incluído (padrão: hoje, em UTC)"),
    connection_id: list[str] = Query([], description="Conexões; repita o parâmetro para mais de uma"),
    module_id: str | None = Query(None, description="Parte do sistema (épico)"),
    issue_type: str = Query("Bug", alias="type", description='Tipo do ticket, ou "all" para todos'),
) -> tuple[Period, RecurrenceFilters]:
    """Período e recorte pedidos pela tela, validados."""
    last = last or datetime.now(timezone.utc).date()
    first = first or last - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
    if first > last:
        raise HTTPException(status_code=422, detail='"from" must be on or before "to"')
    if (last - first).days >= MAX_PERIOD_DAYS:
        raise HTTPException(status_code=422, detail=f"The period can have at most {MAX_PERIOD_DAYS} days")
    # Épico não é opção de filtro: ele não conta como ticket (D10)
    types = {t.value.lower(): t.value for t in IssueType if t is not IssueType.EPIC}
    wanted = issue_type.strip().lower()
    if wanted != "all" and wanted not in types:
        raise HTTPException(status_code=422, detail=f'"type" must be "all" or one of: {", ".join(types.values())}')
    filters = RecurrenceFilters(
        issue_type=None if wanted == "all" else types[wanted],
        connection_ids=tuple(connection_id),
        module_id=module_id,
    )
    return Period(first, last), filters


@router.get("/recurrence")
def get_recurrence(
    scope: tuple[Period, RecurrenceFilters] = Depends(recurrence_scope),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Novos e recorrentes do período: totais, tendência semanal e partes do sistema com mais problemas."""
    period, filters = scope
    return {
        "from": period.first.isoformat(),
        "to": period.last.isoformat(),
        "type": filters.issue_type or "all",
        **recurrence_summary(db, period, filters),
    }


@router.get("/recurrence/tickets")
def get_recurrence_tickets(
    kind: Literal["new", "recurring", "duplicate"] = Query(..., description="Lista: novos, recorrentes ou duplicatas"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    scope: tuple[Period, RecurrenceFilters] = Depends(recurrence_scope),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Tickets do período de uma das listas, os mais recentes primeiro, em páginas."""
    period, filters = scope
    return recurrence_tickets(db, period, filters, kind, limit, offset)
