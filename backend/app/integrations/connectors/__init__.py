"""
Conectores de ferramentas de gestão (Jira, GitHub, Azure DevOps, Trello...).

Para adicionar uma ferramenta: implemente um Connector (base.py) que traduza a API
para RawTicket, defina o mapping padrão e registre em CONNECTORS. API e frontend
descobrem o novo conector sozinhos via GET /api/connectors.
"""
from typing import Any

from app.domain.enums import Provider
from app.domain.schemas import IssueIngestPayload
from app.integrations.connectors.azure_devops import AzureDevOpsConnector
from app.integrations.connectors.base import Connector, ConnectorError, RawTicket, StatusChange
from app.integrations.connectors.github import GitHubConnector
from app.integrations.connectors.jira import JiraConnector
from app.integrations.connectors.mapping import ConnectorMapping, normalize, resolve_status
from app.integrations.connectors.trello import TrelloConnector

CONNECTORS: dict[Provider, Connector] = {
    connector.provider: connector
    for connector in (JiraConnector(), GitHubConnector(), AzureDevOpsConnector(), TrelloConnector())
}


def get_connector(provider: str) -> Connector:
    """Conector pelo id do provider (ex.: "trello"); KeyError se não existir."""
    try:
        return CONNECTORS[Provider(provider)]
    except ValueError as exc:
        raise KeyError(provider) from exc


def _parse_with_default_mapping(provider: Provider, payload: dict[str, Any]) -> IssueIngestPayload:
    # Webhooks ainda usam o mapping padrão; mapping por conexão salva chega no M2
    connector = CONNECTORS[provider]
    return normalize(connector.parse_webhook(payload), connector.default_mapping())


def parse_github_issue_webhook(payload: dict[str, Any]) -> IssueIngestPayload:
    return _parse_with_default_mapping(Provider.GITHUB, payload)


def parse_jira_issue_webhook(payload: dict[str, Any]) -> IssueIngestPayload:
    return _parse_with_default_mapping(Provider.JIRA, payload)


def parse_azure_devops_webhook(payload: dict[str, Any]) -> IssueIngestPayload:
    return _parse_with_default_mapping(Provider.AZURE_DEVOPS, payload)


__all__ = [
    "CONNECTORS",
    "Connector",
    "ConnectorError",
    "ConnectorMapping",
    "RawTicket",
    "StatusChange",
    "get_connector",
    "normalize",
    "resolve_status",
    "parse_azure_devops_webhook",
    "parse_github_issue_webhook",
    "parse_jira_issue_webhook",
]
