"""M1: contexto da ferramenta de origem (provider, projeto, tipo, responsável, link) e métricas só de bugs."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.db.base import Base
import app.db.models
from app.domain.enums import IssueType, Provider
from app.integrations.connectors import (
    parse_azure_devops_webhook,
    parse_github_issue_webhook,
    parse_jira_issue_webhook,
)
from app.main import app
from app.metrics.defects import calculate_escape_rate, count_open_s1_production_defects

API_HEADERS = {"X-API-Key": "qa-secret-token"}


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(bind=engine)

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        c.session_factory = TestingSessionLocal
        yield c
    app.dependency_overrides.clear()


def test_issue_type_normalization():
    assert IssueType.from_raw("Bug") == IssueType.BUG
    assert IssueType.from_raw("Production Incident") == IssueType.BUG
    assert IssueType.from_raw("User Story") == IssueType.STORY
    assert IssueType.from_raw("Epic") == IssueType.EPIC
    assert IssueType.from_raw("Sub-task") == IssueType.TASK
    assert IssueType.from_raw("Spike") == IssueType.OTHER
    assert IssueType.from_raw(None) == IssueType.OTHER


def test_github_parser_fills_source_context():
    parsed = parse_github_issue_webhook(
        {
            "repository": {"name": "checkout", "full_name": "acme/checkout"},
            "issue": {
                "number": 12,
                "title": "Crash",
                "state": "open",
                "html_url": "https://github.com/acme/checkout/issues/12",
                "assignee": {"login": "maria-qa"},
                "labels": [{"name": "bug"}, {"name": "module:Payments"}],
            },
        }
    )
    assert parsed.provider == Provider.GITHUB
    assert parsed.project == "acme/checkout"
    assert parsed.issue_type == IssueType.BUG
    assert parsed.assignee == "maria-qa"
    assert parsed.source_url == "https://github.com/acme/checkout/issues/12"
    assert parsed.labels == ["bug", "module:Payments"]


def test_github_issue_without_bug_signals_is_not_a_bug():
    parsed = parse_github_issue_webhook(
        {"issue": {"number": 3, "title": "Add dark mode", "labels": [{"name": "enhancement"}]}}
    )
    assert parsed.issue_type == IssueType.OTHER


def test_jira_parser_fills_source_context():
    parsed = parse_jira_issue_webhook(
        {
            "issue": {
                "key": "SHOP-77",
                "self": "https://acme.atlassian.net/rest/api/3/issue/10077",
                "fields": {
                    "summary": "Checkout flow redesign",
                    "issuetype": {"name": "Story"},
                    "project": {"key": "SHOP"},
                    "assignee": {"displayName": "João QA"},
                    "status": {"name": "Ready for QA", "statusCategory": {"key": "indeterminate"}},
                    "labels": ["frontend"],
                },
            }
        }
    )
    assert parsed.provider == Provider.JIRA
    assert parsed.project == "SHOP"
    assert parsed.issue_type == IssueType.STORY
    assert parsed.assignee == "João QA"
    assert parsed.raw_status == "Ready for QA"
    assert parsed.source_url == "https://acme.atlassian.net/browse/SHOP-77"


def test_azure_devops_parser_fills_source_context():
    parsed = parse_azure_devops_webhook(
        {
            "resource": {
                "id": 42,
                "url": "https://dev.azure.com/acme/_apis/wit/workItems/42",
                "fields": {
                    "System.Title": "Login fails",
                    "System.WorkItemType": "Bug",
                    "System.TeamProject": "Storefront",
                    "System.AssignedTo": {"displayName": "Ana QA"},
                    "System.State": "Active",
                    "System.Tags": "regression; production",
                },
            }
        }
    )
    assert parsed.provider == Provider.AZURE_DEVOPS
    assert parsed.project == "Storefront"
    assert parsed.issue_type == IssueType.BUG
    assert parsed.assignee == "Ana QA"
    assert parsed.raw_status == "Active"
    assert parsed.source_url == "https://dev.azure.com/acme/_workitems/edit/42"
    assert parsed.labels == ["regression", "production"]


def test_issues_endpoint_returns_stored_provider_and_context(client):
    payload = {
        "external_key": "CARD-9",
        "title": "Broken filter",
        "severity": "High",
        "status": "Open",
        "found_in": "Pre-Release",
        "module_name": "Search",
        "provider": "trello",
        "project": "QA Board",
        "source_url": "https://trello.com/c/abc123",
    }
    assert client.post("/api/ingest/issue", json=payload, headers=API_HEADERS).status_code == 201

    ticket = client.get("/api/metrics/issues").json()[0]
    # Antes, qualquer chave sem prefixo GH-/ADO- era rotulada como Jira
    assert ticket["provider"] == "Trello"
    assert ticket["project"] == "QA Board"
    assert ticket["issue_type"] == "Bug"
    assert ticket["source_url"] == "https://trello.com/c/abc123"


def test_defect_metrics_ignore_non_bug_tickets(client):
    now = datetime.now(timezone.utc).isoformat()
    base = {
        "severity": "Critical",
        "status": "Open",
        "found_in": "Production",
        "module_name": "Checkout",
        "created_at": now,
    }
    client.post(
        "/api/ingest/issue",
        json={**base, "external_key": "SHOP-1", "title": "Prod bug", "issue_type": "Bug"},
        headers=API_HEADERS,
    )
    client.post(
        "/api/ingest/issue",
        json={**base, "external_key": "SHOP-2", "title": "Prod story", "issue_type": "Story"},
        headers=API_HEADERS,
    )

    with client.session_factory() as session:
        assert count_open_s1_production_defects(session) == 1
        escape = calculate_escape_rate(session, window_days=30)
        assert escape.total_defects == 1
        assert escape.escaped_defects == 1

    # O board continua mostrando todos os tickets
    assert len(client.get("/api/metrics/issues").json()) == 2
