"""
Contrato comum dos conectores.

Cada ferramenta só traduz a própria API para um RawTicket (sem regras de negócio).
Toda a interpretação — status, severidade, tipo, módulo, ambiente — fica no
ConnectorMapping, que cada time pode sobrescrever.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import socket
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
from pydantic import BaseModel

from app.domain.enums import Provider

if TYPE_CHECKING:
    from app.integrations.connectors.mapping import ConnectorMapping


class ConnectorError(Exception):
    """Falha ao falar com a ferramenta. A mensagem nunca inclui credenciais."""


@dataclass
class StatusChange:
    """Entrada do ticket num status, como a ferramenta registrou no histórico."""

    at: datetime
    raw_status: str | None
    category: str | None = None
    actor: str | None = None

@dataclass
class EpicRef:
    """Épico ao qual o ticket pertence na ferramenta."""

    # Chave estável do épico (ex.: SHOP-12, ADO-40): continua igual se ele for renomeado
    key: str
    name: str
    url: str | None = None

@dataclass
class TicketLink:
    """Link do ticket com outro da mesma ferramenta (ex.: duplicata), como o time marcou."""

    # Tipo do link na ferramenta (ex.: "Duplicate"); o mapping escolhe quais marcam repetição
    link_type: str
    # Chave do outro ticket, no formato do external_key (ex.: SHOP-12, ADO-40)
    other_key: str
    # Sentido do link: True quando este ticket é a cópia ("duplicates" no Jira, "Duplicate Of" no Azure)
    is_copy: bool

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
    # Última alteração na ferramenta: data da transição final quando ela não aparece no histórico
    updated_at: datetime | None = None
    resolved_at: datetime | None = None
    closed_at: datetime | None = None
    # Histórico completo de status, começando pelo status inicial na criação.
    # None = a ferramenta não forneceu (ou só parte dele): as transições são reconstruídas.
    history: list[StatusChange] | None = None
    # Épico do ticket, quando o conector consegue descobrir (Jira, Azure DevOps)
    epic: EpicRef | None = None
    # Pai direto na ferramenta (ex.: a story de um sub-task, a feature de um bug no Azure)
    parent_key: str | None = None
    # Links com outros tickets. None = a ferramenta não mandou (ex.: webhook): ficam os gravados
    links: list[TicketLink] | None = None

class Connector(ABC):
    provider: ClassVar[Provider]
    label: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]
    supports_webhooks: ClassVar[bool] = False
    # O histórico vem junto na mesma busca (barato): o sync incremental também traz
    history_on_incremental: ClassVar[bool] = False
    # Origens da parte do sistema que a tela oferece: (valor no mapping, rótulo); a primeira é o padrão
    module_sources: ClassVar[tuple[tuple[str, str], ...]] = (("labels", "Label with prefix"),)
    # A ferramenta tem links entre tickets (ex.: duplicatas): a tela oferece os tipos que marcam repetição
    supports_duplicate_links: ClassVar[bool] = False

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
        history: bool = False,
        updated_since: datetime | None = None,
    ) -> list[RawTicket]:
        """
        Busca até `max_results` tickets, os mais recentes primeiro, paginando o que for preciso.
        `history=True` traz também o histórico de status (sync); o preview não precisa.
        `updated_since` limita aos tickets alterados desde então (sync incremental).
        `transport` permite testar sem rede.
        """

    def parse_webhook(self, payload: dict[str, Any]) -> RawTicket:
        raise NotImplementedError(f"{self.label} webhooks are not supported yet")

    # Como a ferramenta configura o webhook desta conexão (mostrado no painel de conexões)
    webhook_setup: ClassVar[str] = ""

    def verify_webhook(self, headers: Mapping[str, str], body: bytes, secret: str) -> bool:
        """A chamada veio mesmo da ferramenta? Cada uma prova de um jeito (assinatura, senha...)."""
        return False

    def webhook_action(self, headers: Mapping[str, str], payload: dict[str, Any]) -> str:
        """
        "ticket" para gravar, "delete" quando o ticket foi apagado na ferramenta,
        "ping" para o teste de configuração, "ignore" para o resto.
        """
        return "ticket"


ALLOWED_HOSTS_ENV = "CONNECTOR_ALLOWED_HOSTS"


def resolve_host(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})


def _allowed_entries() -> list[str]:
    return [e.strip().lower() for e in os.getenv(ALLOWED_HOSTS_ENV, "").split(",") if e.strip()]


def _in_allowlist(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, entries: list[str]) -> bool:
    for entry in entries:
        try:
            if ip in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def check_host(url: httpx.URL) -> None:
    """
    Recusa endereços privados, locais e de metadados de nuvem (SSRF): as URLs do Jira e do
    Azure DevOps vêm do usuário e o servidor faz a requisição com credenciais. Servidores
    internos legítimos entram em CONNECTOR_ALLOWED_HOSTS (hosts, IPs ou faixas CIDR).

    Limite conhecido: a checagem resolve o DNS antes do httpx, então um DNS que muda de
    resposta entre as duas consultas (rebinding) não é coberto.
    """
    host = (url.host or "").lower()
    entries = _allowed_entries()
    if host in entries:
        return
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(a) for a in resolve_host(host)]
        except OSError as exc:
            raise ConnectorError(f"Could not resolve {host}. Check the URL.") from exc
    for ip in addresses:
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_global or _in_allowlist(ip, entries):
            continue
        raise ConnectorError(
            f"{host} points to a private or local address. "
            f"If it's your own server, add it to {ALLOWED_HOSTS_ENV}."
        )


def _guard_request(request: httpx.Request) -> None:
    check_host(request.url)


def http_client(transport: httpx.BaseTransport | None = None, **kwargs: Any) -> httpx.Client:
    kwargs.setdefault("timeout", 15.0)
    # Vale para todas as requisições, inclusive as de redirect
    hooks = dict(kwargs.pop("event_hooks", None) or {})
    hooks["request"] = [_guard_request, *hooks.get("request", [])]
    return httpx.Client(transport=transport, event_hooks=hooks, **kwargs)


def signature_matches(secret: str, body: bytes, header_value: str | None) -> bool:
    """Assinatura HMAC-SHA256 no formato "sha256=<hex>" (GitHub, Jira)."""
    if not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value.removeprefix("sha256="))


def basic_auth_password_matches(secret: str, header_value: str | None) -> bool:
    """Senha de um header Authorization: Basic (o usuário é ignorado)."""
    if not header_value or not header_value.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(header_value[6:].strip(), validate=True).decode()
    except (ValueError, UnicodeDecodeError):
        return False
    _, _, password = decoded.partition(":")
    return hmac.compare_digest(password.encode(), secret.encode())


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
