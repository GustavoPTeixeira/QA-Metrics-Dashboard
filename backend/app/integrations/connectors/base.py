"""
Contrato comum dos conectores.

Cada ferramenta só traduz a própria API para um RawTicket (sem regras de negócio).
Toda a interpretação — status, severidade, tipo, módulo, ambiente — fica no
ConnectorMapping, que cada time pode sobrescrever.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
from pydantic import BaseModel

from app.domain.enums import Provider

if TYPE_CHECKING:
    from app.integrations.connectors.mapping import ConnectorMapping


class ConnectorError(Exception):
    """Falha ao falar com a ferramenta. A mensagem nunca inclui credenciais."""


@dataclass
class RawTicket:
    """Ticket como a ferramenta o descreve, ainda sem interpretação."""

    provider: Provider
    external_key: str
    title: str
    raw_status: str | None = None
    # Agrupamento de status da própria ferramenta (ex.: statusCategory do Jira), usado como fallback
    status_category: str | None = None
    raw_type: str | None = None
    labels: list[str] = field(default_factory=list)
    # Campos extras achatados para texto, lidos pelo mapping via "field:<nome>"
    fields: dict[str, str] = field(default_factory=dict)
    project: str | None = None
    assignee: str | None = None
    actor: str = "sync"
    source_url: str | None = None
    created_at: datetime | None = None
    resolved_at: datetime | None = None
    closed_at: datetime | None = None


class Connector(ABC):
    provider: ClassVar[Provider]
    label: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]
    supports_webhooks: ClassVar[bool] = False

    @abstractmethod
    def default_mapping(self) -> ConnectorMapping:
        """Mapping usado quando o time não configurou nada."""

    @abstractmethod
    def fetch(
        self,
        config: BaseModel,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
    ) -> list[RawTicket]:
        """Busca tickets na API da ferramenta. `transport` permite testar sem rede."""

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        raise NotImplementedError(f"{self.label} webhooks are not supported yet")


def http_client(transport: httpx.BaseTransport | None = None, **kwargs: Any) -> httpx.Client:
    kwargs.setdefault("timeout", 15.0)
    return httpx.Client(transport=transport, **kwargs)


def check_response(res: httpx.Response, label: str) -> None:
    """Erro legível sem a URL da requisição (que pode carregar credenciais)."""
    if not res.is_success:
        raise ConnectorError(f"{label} returned HTTP {res.status_code}: {res.text[:200]}")


def parse_iso_datetime(val: Any) -> datetime | None:
    if not val or not isinstance(val, str):
        return None
    try:
        normalized = val.replace("Z", "+00:00")
        # Jira manda offsets sem ":" (ex.: -0300)
        if len(normalized) >= 5 and (normalized[-5] in ("+", "-")) and ":" not in normalized[-5:]:
            normalized = normalized[:-2] + ":" + normalized[-2:]
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def display_name(person: Any) -> str | None:
    """Extrai um nome legível de um usuário (dict de API ou string)."""
    if isinstance(person, dict):
        return (
            person.get("displayName")
            or person.get("fullName")
            or person.get("login")
            or person.get("username")
            or person.get("name")
            or None
        )
    return str(person) if person else None


def flatten_value(value: Any) -> str | None:
    """Reduz um campo de API (texto, objeto de opção, lista) a um texto que o mapping consegue ler."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("value", "name", "displayName", "key"):
            if value.get(key):
                return str(value[key])
        return None
    if isinstance(value, list):
        return flatten_value(value[0]) if value else None
    return None
