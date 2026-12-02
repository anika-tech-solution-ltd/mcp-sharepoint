import httpx
import pytest
import respx

from mcp_sharepoint.graph import GraphClient, InvalidInputError, NotFoundError, StaticTokenProvider
from mcp_sharepoint.services import GraphSharePointService
from tests.helpers import GRAPH, HR_SITE_ID, graph_fixture

pytestmark = pytest.mark.unit


@pytest.fixture
async def service():
    svc = GraphSharePointService(GraphClient(StaticTokenProvider(), base_url=GRAPH, max_retries=0))
    yield svc
    await svc.aclose()


@respx.mock
async def test_list_sites_maps_fields_and_next_link(service):
    route = respx.get(f"{GRAPH}/sites").mock(
        return_value=httpx.Response(200, json=graph_fixture("sites_search"))
    )
    page = await service.list_sites("hr", 2, None)
    assert route.calls.last.request.url.params["search"] == "hr"
    assert route.calls.last.request.url.params["$top"] == "2"
    assert [s.display_name for s in page.sites] == ["Human Resources", "Projects Hub"]
    assert page.sites[0].web_url == "https://contoso.sharepoint.com/sites/hr"
    assert page.next_page_token.startswith(f"{GRAPH}/sites?")


@respx.mock
async def test_list_sites_follows_page_token(service):
    token = graph_fixture("sites_search")["@odata.nextLink"]
    route = respx.get(url__startswith=f"{GRAPH}/sites").mock(
        return_value=httpx.Response(200, json={"value": []})
    )
    page = await service.list_sites("*", 2, token)
    assert route.calls.last.request.url.params["$skiptoken"] == "UGFnZWQ9VFJVRQ"
    assert page.sites == [] and page.next_page_token is None


async def test_list_sites_rejects_foreign_page_token(service):
    with pytest.raises(InvalidInputError):
        await service.list_sites("*", 2, "https://attacker.example/steal")


@respx.mock
async def test_get_site_by_url(service):
    route = respx.get(f"{GRAPH}/sites/contoso.sharepoint.com:/sites/hr").mock(
        return_value=httpx.Response(200, json=graph_fixture("site_hr"))
    )
    site = await service.get_site("https://contoso.sharepoint.com/sites/hr/SitePages/Home.aspx")
    assert route.called
    assert site.id == HR_SITE_ID
    assert site.hostname == "contoso.sharepoint.com"
    assert site.is_root is False


@respx.mock
async def test_get_site_not_found(service):
    respx.get(f"{GRAPH}/sites/root").mock(
        return_value=httpx.Response(404, json={"error": {"code": "itemNotFound", "message": "nope"}})
    )
    with pytest.raises(NotFoundError):
        await service.get_site("root")


@respx.mock
async def test_list_lists_resolves_url_then_hides_hidden_lists(service):
    resolve = respx.get(f"{GRAPH}/sites/contoso.sharepoint.com:/sites/hr").mock(
        return_value=httpx.Response(200, json={"id": HR_SITE_ID})
    )
    lists = respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists").mock(
        return_value=httpx.Response(200, json=graph_fixture("lists_hr"))
    )
    page = await service.list_lists("https://contoso.sharepoint.com/sites/hr", False, 50, None)
    assert resolve.called and lists.called
    assert page.site_id == HR_SITE_ID
    assert [lst.display_name for lst in page.lists] == ["Policies", "Documents"]
    assert page.lists[1].is_document_library is True


@respx.mock
async def test_list_lists_with_site_id_skips_resolution_and_can_include_hidden(service):
    route = respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists").mock(
        return_value=httpx.Response(200, json=graph_fixture("lists_hr"))
    )
    page = await service.list_lists(HR_SITE_ID, True, 50, None)
    assert route.call_count == 1
    assert len(page.lists) == 3 and page.lists[2].hidden is True


@respx.mock
async def test_list_items_maps_items_and_strips_etags(service):
    route = respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists/Policies/items").mock(
        return_value=httpx.Response(200, json=graph_fixture("items_policies"))
    )
    page = await service.list_items(
        HR_SITE_ID, "Policies", top=2, filter=None, order_by=None, fields=None, page_token=None
    )
    req = route.calls.last.request
    assert req.url.params["$expand"] == "fields"
    assert "Prefer" not in req.headers
    first, second = page.items
    assert first.fields == {
        "id": "1",
        "Title": "Annual Leave Policy",
        "Category": "Leave",
        "Status": "Published",
        "Version": 3,
    }
    assert first.created_by == "admin@contoso.onmicrosoft.com"
    assert first.last_modified_by == "Jane Smith"
    assert second.created_by == "Migration Agent"
    assert second.last_modified_by is None
    assert page.next_page_token is not None


@respx.mock
async def test_list_items_filter_order_and_select_set_prefer_header(service):
    route = respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists/Policies/items").mock(
        return_value=httpx.Response(200, json={"value": []})
    )
    await service.list_items(
        HR_SITE_ID,
        "Policies",
        top=10,
        filter="fields/Status eq 'Published'",
        order_by="fields/Title desc",
        fields=["Title", "Status"],
        page_token=None,
    )
    req = route.calls.last.request
    assert req.url.params["$filter"] == "fields/Status eq 'Published'"
    assert req.url.params["$orderby"] == "fields/Title desc"
    assert req.url.params["$expand"] == "fields($select=Title,Status)"
    assert req.headers["Prefer"] == "HonorNonIndexedQueriesWarningMayFailRandomly"


async def test_list_items_rejects_bad_field_names(service):
    with pytest.raises(InvalidInputError, match="Invalid field name"):
        await service.list_items(
            HR_SITE_ID,
            "Policies",
            top=1,
            filter=None,
            order_by=None,
            fields=["Title", "x);$expand=evil"],
            page_token=None,
        )


@respx.mock
async def test_list_items_encodes_list_title(service):
    route = respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists/Shared%20Documents/items").mock(
        return_value=httpx.Response(200, json={"value": []})
    )
    await service.list_items(
        HR_SITE_ID, "Shared Documents", top=1, filter=None, order_by=None, fields=None, page_token=None
    )
    assert route.called


@respx.mock
async def test_get_item(service):
    item = graph_fixture("items_policies")["value"][0]
    route = respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists/Policies/items/1").mock(
        return_value=httpx.Response(200, json=item)
    )
    result = await service.get_item(HR_SITE_ID, "Policies", "1")
    assert route.calls.last.request.url.params["$expand"] == "fields"
    assert result.id == "1" and result.content_type == "Item"


async def test_get_item_validates_id_before_calling_graph(service):
    with pytest.raises(InvalidInputError):
        await service.get_item(HR_SITE_ID, "Policies", "1/../../2")
