"""Parte do sistema (V1, etapa 1): como cada conector descobre o épico do ticket."""
import json

import httpx

from app.domain.enums import IssueType
from app.integrations.connectors import get_connector, normalize
from app.integrations.connectors.azure_devops import AzureDevOpsConfig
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

    # O próprio épico é a parte do sistema dele e não conta como ticket (D10), mesmo com o tipo traduzido
    epic = jira.parse_webhook({"issue": checkout})
    assert epic.epic.key == "SHOP-12"
    assert normalize(epic, jira.default_mapping()).issue_type == IssueType.EPIC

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


# ---------------------------------------------------------------- Azure DevOps

ADO_ORG = "https://dev.azure.com/acme"
ADO_CONFIG = AzureDevOpsConfig(org_url=ADO_ORG, project="Shop", pat="p")


def _ado_item(item_id, type_name="Bug", parent=None, title=None):
    """Work item no formato da API; `parent` é o ID do pai (System.Parent)."""
    fields = {"System.Title": title or f"{type_name} {item_id}", "System.WorkItemType": type_name, "System.State": "New"}
    if parent:
        fields["System.Parent"] = parent
    return {"id": item_id, "url": f"{ADO_ORG}/_apis/wit/workItems/{item_id}", "fields": fields}


def _ado_api(items, ancestors, seen, ancestor_status=200):
    """O projeto devolve `items`; a organização devolve os `ancestors` pedidos (null para os que não voltam)."""
    by_id = {a["id"]: a for a in ancestors}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path, params = request.url.path, request.url.params
        if path == "/acme/Shop/_apis/wit/wiql":
            return httpx.Response(200, json={"workItems": [{"id": i["id"]} for i in items]})
        if path == "/acme/Shop/_apis/wit/workitems":
            return httpx.Response(200, json={"value": items})
        if path == "/acme/_apis/wit/workitems":
            if ancestor_status != 200:
                return httpx.Response(ancestor_status)
            return httpx.Response(200, json={"value": [by_id.get(int(i)) for i in params["ids"].split(",")]})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_azure_devops_epic_is_the_item_itself_or_found_in_the_sync():
    ado = get_connector("azure-devops")
    # Webhook: o pai vem só como ID; o épico vem no sync ou do pai já gravado
    bug = ado.parse_webhook({"eventType": "workitem.updated", "resource": {"workItemId": 3, "revision": _ado_item(3, parent=30)}})
    assert (bug.epic, bug.parent_key) == (None, "ADO-30")
    ticket = normalize(bug, ado.default_mapping())
    assert (ticket.module_name, ticket.module_source, ticket.parent_key) == ("No epic", "epic", "ADO-30")

    # Um Epic é a parte do sistema dele
    epic = ado.parse_webhook({"resource": _ado_item(40, "Epic", title="Checkout")})
    assert epic.epic == EpicRef("ADO-40", "Checkout", f"{ADO_ORG}/_workitems/edit/40")
    assert normalize(epic, ado.default_mapping()).issue_type == IssueType.EPIC


def test_azure_devops_sync_climbs_to_the_epic_level_by_level():
    ado = get_connector("azure-devops")
    items = [
        _ado_item(1, parent=2),  # Bug > Story (veio na busca) > Feature > Epic
        _ado_item(2, "User Story", parent=20),
        _ado_item(3, parent=30),  # Bug direto numa Feature
        _ado_item(4, "Task", parent=99),  # Pai apagado ou sem permissão
        _ado_item(5, "Epic", title="Payments"),
    ]
    ancestors = [
        _ado_item(20, "Feature", parent=40),
        _ado_item(30, "Feature", parent=40),
        _ado_item(40, "Epic", title="Checkout"),
    ]
    seen: list[httpx.Request] = []
    tickets = ado.fetch(ADO_CONFIG, ado.default_mapping(), 50, transport=_ado_api(items, ancestors, seen))

    epics = {t.external_key: t.epic.key if t.epic else None for t in tickets}
    assert epics == {"ADO-1": "ADO-40", "ADO-2": "ADO-40", "ADO-3": "ADO-40", "ADO-4": None, "ADO-5": "ADO-5"}
    assert next(t for t in tickets if t.external_key == "ADO-1").epic.name == "Checkout"
    # Um nível por chamada, só com os pais que faltam, na organização (o Epic pode estar em outro projeto)
    lookups = [r.url.params for r in seen if r.url.path == "/acme/_apis/wit/workitems"]
    assert [p["ids"] for p in lookups] == ["20,30,99", "40"]
    assert lookups[0]["errorPolicy"] == "omit"
    assert "System.Parent" in lookups[0]["fields"]


def test_azure_devops_sync_without_access_to_parents_or_with_area_path():
    ado = get_connector("azure-devops")
    items = [_ado_item(3, parent=30)]

    # Sem acesso aos pais: o sync segue e o item leva o pai para herdar o épico dele
    [bug] = ado.fetch(ADO_CONFIG, ado.default_mapping(), 50, transport=_ado_api(items, [], [], ancestor_status=403))
    assert (bug.epic, bug.parent_key) == (None, "ADO-30")

    # Com Area Path como parte do sistema, não há busca extra
    seen: list[httpx.Request] = []
    area = ado.default_mapping().merged({"module_source": "field:area"})
    ado.fetch(ADO_CONFIG, area, 50, transport=_ado_api(items, [], seen))
    assert not any(r.url.path == "/acme/_apis/wit/workitems" for r in seen)


# ---------------------------------------------------------------- GitHub


def _gh_issue(number, labels=(), milestone=None):
    issue = {"number": number, "title": f"Issue {number}", "state": "open", "labels": [{"name": n} for n in labels]}
    if milestone:
        issue["milestone"] = {"number": 1, "title": milestone}
    return {"issue": issue, "repository": {"name": "shop", "full_name": "acme/shop"}}


def test_github_part_of_the_system_comes_from_epic_labels_or_the_milestone():
    github = get_connector("github")
    default = github.default_mapping()

    tagged = github.parse_webhook(_gh_issue(1, ["bug", "Epic: Checkout"], milestone="Release 2.4"))
    ticket = normalize(tagged, default)
    assert (ticket.module_name, ticket.module_source, ticket.module_key) == ("Checkout", "labels", None)
    # O prefixo antigo "module:" não vale mais por padrão: sem label "epic:", fica em "No epic"
    assert normalize(github.parse_webhook(_gh_issue(2, ["bug", "module:Checkout"])), default).module_name == "No epic"

    # Milestone como parte do sistema, escolhido no mapping da conexão
    by_milestone = default.merged({"module_source": "field:milestone"})
    assert normalize(tagged, by_milestone).module_name == "Release 2.4"
    assert normalize(github.parse_webhook(_gh_issue(3, ["bug"])), by_milestone).module_name == "No epic"
