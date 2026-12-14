"""
Trello: não tem status nem data de resolução, só listas.

- O status vem do nome da lista (mapeável por time); card arquivado vira "Archived".
- A data de resolução é reconstruída das movimentações de lista do board: a primeira
  vez que o card entrou numa lista mapeada como Resolved/Closed. Sem isso, o MTTR de
  todo card do Trello seria o horário do sync.
"""
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import IssueStatus, IssueType, Provider
from app.integrations.connectors.base import (
    Connector,
    RawTicket,
    check_response,
    http_client,
    parse_iso_datetime,
)
from app.integrations.connectors.github import LABEL_SEVERITY_MAP
from app.integrations.connectors.mapping import ConnectorMapping

API = "https://api.trello.com/1"
ARCHIVED = "Archived"
RESOLVED_LIKE = (IssueStatus.RESOLVED, IssueStatus.CLOSED)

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
            module_source="labels",
            module_label_prefix="module:",
        )

    def fetch(
        self,
        config: TrelloConfig,
        mapping: ConnectorMapping,
        max_results: int,
        transport: httpx.BaseTransport | None = None,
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
            # TODO(M2): paginar o histórico; acima de 1000 ações cai no fallback de dateLastActivity
            actions = get(
                f"/boards/{board_id}/actions",
                filter="updateCard:idList,updateCard:closed",
                limit=1000,
            )

        list_names = {lst["id"]: lst.get("name", "") for lst in lists}
        member_names = {m["id"]: m.get("fullName") or m.get("username") for m in members}

        moves: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
        archived_at: dict[str, datetime] = {}
        for action in actions:
            data = action.get("data") or {}
            card_id = (data.get("card") or {}).get("id")
            when = parse_iso_datetime(action.get("date"))
            if not card_id or not when:
                continue
            if (data.get("listAfter") or {}).get("id"):
                moves[card_id].append((when, data["listAfter"]["id"]))
            elif (data.get("card") or {}).get("closed") is True:
                archived_at[card_id] = max(when, archived_at.get(card_id, when))

        def list_status(list_id: str) -> IssueStatus:
            return mapping.lookup_status(list_names.get(list_id)) or mapping.default_status

        cards = sorted(cards, key=lambda c: c.get("dateLastActivity") or "", reverse=True)[:max_results]
        tickets = []
        for card in cards:
            card_id = card["id"]
            raw_status = ARCHIVED if card.get("closed") else list_names.get(card.get("idList"), "")
            status = mapping.lookup_status(raw_status) or mapping.default_status
            last_activity = parse_iso_datetime(card.get("dateLastActivity"))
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
                    created_at=created_at_from_id(card_id),
                    resolved_at=resolved_at,
                    closed_at=closed_at,
                )
            )
        return tickets
