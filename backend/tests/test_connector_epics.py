"""Parte do sistema (V1, etapa 1): como cada conector descobre o épico do ticket."""
import json

import httpx

from app.integrations.connectors import get_connector, normalize
from app.integrations.connectors.base import EpicRef
from app.integrations.connectors.jira import JiraConfig

# ---------------------------------------------------------------- Jira

JIRA = "https://acme.atlassian.net"
JIRA_CONFIG = JiraConfig(base_url=JIRA, email="qa@acme.test", api_token="t", project_key="SHOP")


def _jira_issue(key, *, level=0, type_name="Bug", parent=None, summary=None):
    """Ticket no formato da API do Jira; `parent` é outro ticket nesse mesmo formato."""
    fields = {
        "summary": summary or f"Ticket {key}",
        "issuetype": {"name": type_name, "hierarchyLevel": level},
        "status": {"name": "Open"},
    }
    if parent:
        fields["parent"] = parent
    return {"key": key, "self": f"{JIRA}/rest/api/3/issue/{key}", "fields": fields}


def _jira_epic(key, summary):
    # Nome do tipo traduzido: quem identifica o épico é o nível 1 na hierarquia
    return _jira_issue(key, level=1, type_name="Épico", summary=summary)


def _jira_api(issues, parents, seen, bulk_status=200):
    """Busca devolve `issues`; a busca em lote devolve só os `parents` pedidos."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/rest/api/3/search/jql":
            return httpx.Response(200, json={"issues": issues, "isLast": True})
        if request.url.path == "/rest/api/3/issue/bulkfetch":
            if bulk_status != 200:
                return httpx.Response(bulk_status)
            keys = json.loads(request.content)["issueIdsOrKeys"]
            return httpx.Response(200, json={"issues": [p for p in parents if p["key"] in keys], "issueErrors": []})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_jira_epic_comes_from_the_parent_or_the_ticket_itself():
    jira = get_connector("jira")
    checkout = _jira_epic("SHOP-12", "Checkout")

    bug = jira.parse_webhook({"issue": _jira_issue("SHOP-1", parent=checkout)})
    assert bug.epic == EpicRef("SHOP-12", "Checkout", f"{JIRA}/browse/SHOP-12")
    assert bug.parent_key == "SHOP-12"
    ticket = normalize(bug, jira.default_mapping())
    assert (ticket.module_name, ticket.module_key, ticket.module_source) == ("Checkout", "SHOP-12", "epic")

    # O próprio épico é a parte do sistema dele
    assert jira.parse_webhook({"issue": checkout}).epic.key == "SHOP-12"

    # Sem hierarchyLevel no payload, vale o nome do tipo
    old = jira.parse_webhook(
        {"issue": {"key": "SHOP-2", "fields": {"parent": {"key": "SHOP-12", "fields": {
            "summary": "Checkout", "issuetype": {"name": "Epic"}}}}}}
    )
    assert old.epic == EpicRef("SHOP-12", "Checkout")

    # Sub-task: o pai é uma story; o épico vem no sync ou da story já gravada
    sub = jira.parse_webhook(
        {"issue": _jira_issue("SHOP-6", level=-1, type_name="Sub-bug", parent=_jira_issue("SHOP-5", type_name="Story"))}
    )
    assert (sub.epic, sub.parent_key) == (None, "SHOP-5")
    assert normalize(sub, jira.default_mapping()).module_name == "No epic"


def test_jira_sync_finds_the_epic_of_subtasks():
    jira = get_connector("jira")
    checkout, payments = _jira_epic("SHOP-12", "Checkout"), _jira_epic("SHOP-40", "Payments")
    issues = [
        _jira_issue("SHOP-5", type_name="Story", parent=checkout),
        _jira_issue("SHOP-6", level=-1, parent=_jira_issue("SHOP-5", type_name="Story")),
        _jira_issue("SHOP-7", level=-1, parent=_jira_issue("SHOP-9", type_name="Story")),
        # Pai que o usuário não pode ver: a busca em lote não devolve
        _jira_issue("SHOP-8", level=-1, parent=_jira_issue("SHOP-99", type_name="Story")),
    ]
    parents = [_jira_issue("SHOP-9", type_name="Story", parent=payments)]
    seen: list[httpx.Request] = []
    tickets = jira.fetch(JIRA_CONFIG, jira.default_mapping(), 50, transport=_jira_api(issues, parents, seen))

    epics = {t.external_key: t.epic.key if t.epic else None for t in tickets}
    assert epics == {"SHOP-5": "SHOP-12", "SHOP-6": "SHOP-12", "SHOP-7": "SHOP-40", "SHOP-8": None}
    assert "parent" in seen[0].url.params["fields"].split(",")
    # Só os pais que não vieram na busca, num lote só
    [bulk] = [r for r in seen if r.url.path.endswith("/bulkfetch")]
    assert json.loads(bulk.content)["issueIdsOrKeys"] == ["SHOP-9", "SHOP-99"]


def test_jira_sync_without_bulk_fetch_or_with_components():
    jira = get_connector("jira")
    issues = [_jira_issue("SHOP-7", level=-1, parent=_jira_issue("SHOP-9", type_name="Story"))]

    # Jira sem busca em lote: o sync segue e o sub-task leva o pai para herdar o épico dele
    seen: list[httpx.Request] = []
    [sub] = jira.fetch(JIRA_CONFIG, jira.default_mapping(), 50, transport=_jira_api(issues, [], seen, bulk_status=404))
    assert (sub.epic, sub.parent_key) == (None, "SHOP-9")

    # Com componentes como parte do sistema, não há busca extra
    seen = []
    components = jira.default_mapping().merged({"module_source": "field:components"})
    jira.fetch(JIRA_CONFIG, components, 50, transport=_jira_api(issues, [], seen))
    assert [r.url.path for r in seen] == ["/rest/api/3/search/jql"]