"""
Trello: não tem status nem data de resolução, só listas.

- O status vem do nome da lista (mapeável por time); card arquivado vira "Archived".
- A data de resolução é reconstruída das movimentações de lista do board: a primeira
  vez que o card entrou numa lista mapeada como Resolved/Closed. Sem isso, o MTTR de
  todo card do Trello seria o horário do sync.
"""
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider
from app.integrations.connectors.base import (
    Connector,
    RawTicket,
    StatusChange,
    check_response,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.github import LABEL_SEVERITY_MAP
from app.integrations.connectors.mapping import ConnectorMapping

API = "https://api.trello.com/1"
ARCHIVED = "Archived"
RESOLVED_LIKE = (IssueStatus.RESOLVED, IssueStatus.CLOSED)

# Ações que criam um card no board, movimentações e arquivamento
CREATE_ACTIONS = ("createCard", "copyCard", "convertToCardFromCheckItem", "moveCardToBoard")
ACTION_FILTER = ",".join([*CREATE_ACTIONS, "updateCard:idList", "updateCard:closed"])
ACTION_PAGE = 1000
# Teto de 20 mil ações; cards mais antigos que isso ficam com a resolução reconstruída
MAX_ACTION_PAGES = 20

# Nomes de lista comuns em boards de QA; o time ajusta no preview
DEFAULT_LISTS: dict[IssueStatus, list[str]] = {
    IssueStatus.OPEN: ["backlog", "to do", "todo", "open", "new", "inbox", "bugs", "reported", "triage", "icebox"],
    IssueStatus.IN_PROGRESS: ["doing", "in progress", "in dev", "in development", "development", "in review", "code review", "review"],
    # Corrigido, aguardando verificação do QA
    IssueStatus.RESOLVED: ["ready for qa", "in qa", "qa", "testing", "in test", "ready for test", "to verify", "verify", "fixed", "resolved"],
    IssueStatus.CLOSED: ["done", "closed", "verified", "released", "shipped", "complete", "completed", ARCHIVED],
}


class TrelloConfig(BaseModel):
    board: str = Field(
        title="Board URL or ID",
        min_length=3,
        json_schema_extra={"placeholder": "https://trello.com/b/AbCd1234/qa-bugs"},
    )
    api_key: str = Field(title="API key", min_length=1, json_schema_extra={"format": "password"})
    token: str = Field(title="Token", min_length=1, json_schema_extra={"format": "password"})


def board_id_from(value: str) -> str:
    match = re.search(r"trello\.com/b/([A-Za-z0-9]+)", value)
    return match.group(1) if match else value.strip().strip("/")


def created_at_from_id(object_id: str) -> datetime | None:
    """IDs do Trello começam com o timestamp Unix de criação (8 dígitos hex)."""
    try:
        return datetime.fromtimestamp(int(object_id[:8], 16), tz=timezone.utc)
    except (ValueError, TypeError):
        return None


class TrelloConnector(Connector):
    provider = Provider.TRELLO
    label = "Trello"
    config_model = TrelloConfig
    supports_webhooks = False

    def default_mapping(self) -> ConnectorMapping:
        return ConnectorMapping(
            status_map={name: status for status, names in DEFAULT_LISTS.items() for name in names},
            severity_source="labels",
            severity_map=LABEL_SEVERITY_MAP,
            bug_labels=["bug", "defect", "regression"],
            infer_bug_from_signals=True,
            default_type=IssueType.OTHER,
            # Parte do sistema: label "epic:<nome>" (o Trello não tem épico)
            module_source="labels",
            module_label_prefix="epic:",
        )

    def fetch(
        self,
        config: TrelloConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
        history: bool = False,
        updated_since: datetime | None = None,
    ) -> list[RawTicket]:
        board_id = board_id_from(config.board)
        # Credenciais no header (não na query string), para não vazarem em URLs de erro/log
        auth = f'OAuth oauth_consumer_key="{config.api_key.strip()}", oauth_token="{config.token.strip()}"'

        with http_client(transport, headers={"Authorization": auth, "Accept": "application/json"}) as client:
            def get(path: str, **params: Any) -> Any:
                res = client.get(f"{API}{path}", params=params)
                check_response(res, "Trello")
                return res.json()

            board = get(f"/boards/{board_id}", fields="name,url")
            lists = get(f"/boards/{board_id}/lists", filter="all", fields="name")
            members = get(f"/boards/{board_id}/members", fields="fullName,username")
            cards = get(
                f"/boards/{board_id}/cards/all",
                fields="name,idList,labels,closed,shortLink,shortUrl,dateLastActivity,idMembers",
            )
            # Preview só precisa da página mais recente; o sync lê o histórico inteiro (até o teto)
            actions, complete = _actions(get, board_id, MAX_ACTION_PAGES if history else 1)

        list_names = {lst["id"]: lst.get("name", "") for lst in lists}
        member_names = {m["id"]: m.get("fullName") or m.get("username") for m in members}
        events = _card_events(actions)
        moves = {
            card_id: [(e.at, e.list_id) for e in card_events if e.kind == "move"]
            for card_id, card_events in events.items()
        }
        archived_at = {
            card_id: max(e.at for e in card_events if e.kind == "archive")
            for card_id, card_events in events.items()
            if any(e.kind == "archive" for e in card_events)
        }
        # Ações vêm da mais nova para a mais antiga: cards criados antes da mais antiga lida
        # têm o histórico incompleto
        oldest_action = min((e.at for card_events in events.values() for e in card_events), default=None)

        def list_status(list_id: str) -> IssueStatus:
            return mapping.lookup_status(list_names.get(list_id)) or mapping.default_status

        if updated_since:
            # A API devolve o board inteiro; o incremental fica com os cards com atividade desde então
            cards = [
                c for c in cards
                if (parse_iso_datetime(c.get("dateLastActivity")) or updated_since) >= updated_since
            ]
        cards = sorted(cards, key=lambda c: c.get("dateLastActivity") or "", reverse=True)[:max_results]
        tickets = []
        for card in cards:
            card_id = card["id"]
            raw_status = ARCHIVED if card.get("closed") else list_names.get(card.get("idList"), "")
            status = mapping.lookup_status(raw_status) or mapping.default_status
            last_activity = parse_iso_datetime(card.get("dateLastActivity"))
            created_at = created_at_from_id(card_id)
            card_moves = sorted(moves.get(card_id, []))

            resolved_at = closed_at = None
            if status in RESOLVED_LIKE:
                entered_done = [when for when, list_id in card_moves if list_status(list_id) in RESOLVED_LIKE]
                if entered_done:
                    # Primeira resolução, como no MTTR das outras ferramentas
                    resolved_at = entered_done[0]
                elif list_status(card.get("idList")) in RESOLVED_LIKE:
                    # Criado direto numa lista de "feito" ou histórico fora da janela de ações
                    resolved_at = last_activity
                # Arquivado sem nunca passar por uma lista de "feito" = não corrigido; fica fora do MTTR
                if status == IssueStatus.CLOSED:
                    entered_closed = [when for when, list_id in card_moves if list_status(list_id) == IssueStatus.CLOSED]
                    closed_at = archived_at.get(card_id) or (entered_closed[-1] if entered_closed else last_activity)

            card_history = None
            covered = complete or (created_at is not None and oldest_action is not None and created_at >= oldest_action)
            if history and created_at and covered:
                card_history = _history(created_at, card, events.get(card_id, []), list_names)

            assignees = [member_names[m] for m in card.get("idMembers", []) if member_names.get(m)]
            tickets.append(
                RawTicket(
                    provider=self.provider,
                    external_key=f"TRELLO-{card.get('shortLink') or card_id}",
                    title=card.get("name") or "Untitled Trello card",
                    raw_status=raw_status or None,
                    labels=[
                        lbl.get("name") or lbl.get("color")
                        for lbl in card.get("labels", [])
                        if lbl.get("name") or lbl.get("color")
                    ],
                    fields={"list": list_names.get(card.get("idList"), "")},
                    project=board.get("name"),
                    assignee=", ".join(assignees)[:200] or None,
                    actor="trello-sync",
                    source_url=card.get("shortUrl"),
                    created_at=created_at,
                    updated_at=last_activity,
                    resolved_at=resolved_at,
                    closed_at=closed_at,
                    history=card_history,
                )
            )
        return tickets


@dataclass
class CardEvent:
    at: datetime
    # "create", "move", "archive" ou "unarchive"
    kind: str
    list_id: str | None = None
    list_before: str | None = None
    actor: str | None = None


def _actions(get: Any, board_id: str, max_pages: int) -> tuple[list[dict], bool]:
    """Ações do board, da mais nova para a mais antiga, paginando por `before`."""
    actions: list[dict] = []
    before = None
    for _ in range(max_pages):
        params: dict[str, Any] = {"filter": ACTION_FILTER, "limit": ACTION_PAGE}
        if before:
            params["before"] = before
        page = get(f"/boards/{board_id}/actions", **params)
        actions.extend(page)
        if len(page) < ACTION_PAGE:
            return actions, True
        before = page[-1].get("id")
        if not before:
            # Sem id não dá para pedir a próxima página: histórico tratado como incompleto
            break
    return actions, False


def _card_events(actions: list[dict]) -> dict[str, list[CardEvent]]:
    events: dict[str, list[CardEvent]] = defaultdict(list)
    for action in actions:
        data = action.get("data") or {}
        card = data.get("card") or {}
        when = parse_iso_datetime(action.get("date"))
        if not card.get("id") or not when:
            continue
        actor = (action.get("memberCreator") or {}).get("fullName")
        if action.get("type") in CREATE_ACTIONS:
            events[card["id"]].append(CardEvent(when, "create", (data.get("list") or {}).get("id"), actor=actor))
        elif (data.get("listAfter") or {}).get("id"):
            events[card["id"]].append(
                CardEvent(when, "move", data["listAfter"]["id"], (data.get("listBefore") or {}).get("id"), actor)
            )
        elif card.get("closed") is True:
            events[card["id"]].append(CardEvent(when, "archive", actor=actor))
        elif card.get("closed") is False and (data.get("old") or {}).get("closed") is True:
            events[card["id"]].append(CardEvent(when, "unarchive", actor=actor))
    return events


def _history(
    created_at: datetime, card: dict, events: list[CardEvent], list_names: dict[str, str]
) -> list[StatusChange]:
    events = sorted(events, key=lambda e: e.at)
    created = next((e for e in events if e.kind == "create" and e.list_id), None)
    first_move = next((e for e in events if e.kind == "move"), None)
    # Lista inicial: a da criação, ou de onde saiu a primeira movimentação; sem nenhuma, Open (padrão)
    current = created.list_id if created else (first_move.list_before if first_move else None)
    if current is None and not first_move:
        current = card.get("idList")

    history = [StatusChange(at=created_at, raw_status=list_names.get(current) if current else None)]
    archived = False
    for event in events:
        if event.kind == "move":
            current = event.list_id
            if not archived:
                history.append(StatusChange(at=event.at, raw_status=list_names.get(current), actor=event.actor))
        elif event.kind == "archive":
            archived = True
            history.append(StatusChange(at=event.at, raw_status=ARCHIVED, actor=event.actor))
        elif event.kind == "unarchive":
            archived = False
            back_to = current or card.get("idList")
            history.append(StatusChange(at=event.at, raw_status=list_names.get(back_to), actor=event.actor))
    return history
