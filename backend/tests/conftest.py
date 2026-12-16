import os

# Nenhum teste usa o banco padrão (todos sobrescrevem get_db); o startup da API também não
# deve tocar no qa_metrics.db de desenvolvimento
os.environ["DATABASE_URL"] = "sqlite://"
# O agendador de sync automático não roda nos testes; os testes chamam start_due_syncs direto
os.environ["SYNC_SCHEDULER"] = "0"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def offline_dns(monkeypatch):
    """Testes não dependem de DNS: todo host resolve para um IP público (o guard de SSRF passa)."""
    monkeypatch.setattr("app.integrations.connectors.base.resolve_host", lambda host: ["93.184.216.34"])
