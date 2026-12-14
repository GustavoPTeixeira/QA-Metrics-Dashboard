import pytest


@pytest.fixture(autouse=True)
def offline_dns(monkeypatch):
    """Testes não dependem de DNS: todo host resolve para um IP público (o guard de SSRF passa)."""
    monkeypatch.setattr("app.integrations.connectors.base.resolve_host", lambda host: ["93.184.216.34"])
