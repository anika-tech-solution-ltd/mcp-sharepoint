import pytest

from mcp_sharepoint.config import Settings
from mcp_sharepoint.graph import InvalidInputError, NotFoundError
from mcp_sharepoint.services import FakeSharePointService, GraphSharePointService, build_service
from mcp_sharepoint.services.fake_service import HR_ID, PROJECTS_ID, ROOT_ID

pytestmark = pytest.mark.unit


@pytest.fixture
def svc():
    return FakeSharePointService()


async def test_list_sites_all_and_search(svc):
    page = await svc.list_sites("*", 10, None)
    assert [s.name for s in page.sites] == ["root", "hr", "projects"]
    assert page.next_page_token is None
    assert [s.name for s in (await svc.list_sites("human", 10, None)).sites] == ["hr"]


async def test_list_sites_pagination(svc):
    first = await svc.list_sites("*", 2, None)
    assert len(first.sites) == 2 and first.next_page_token == "fake:sites:2"
    second = await svc.list_sites("*", 2, first.next_page_token)
    assert [s.name for s in second.sites] == ["projects"] and second.next_page_token is None


@pytest.mark.parametrize("token", ["fake:lists:0", "https://evil", "fake:sites:abc"])
async def test_invalid_page_token(svc, token):
    with pytest.raises(InvalidInputError):
        await svc.list_sites("*", 2, token)


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("root", ROOT_ID),
        ("https://contoso.sharepoint.com", ROOT_ID),
        (HR_ID, HR_ID),
        ("https://contoso.sharepoint.com/sites/HR/SitePages/Home.aspx", HR_ID),
        ("https://contoso.sharepoint.com/sites/projects", PROJECTS_ID),
    ],
)
async def test_get_site_by_any_reference(svc, ref, expected):
    site = await svc.get_site(ref)
    assert site.id == expected
    assert site.is_root == (expected == ROOT_ID)


async def test_get_site_unknown(svc):
    with pytest.raises(NotFoundError):
        await svc.get_site("https://contoso.sharepoint.com/sites/unknown")


async def test_list_lists_hidden_filtering(svc):
    visible = await svc.list_lists(HR_ID, False, 50, None)
    assert [x.display_name for x in visible.lists] == ["Policies", "Documents"]
    everything = await svc.list_lists(HR_ID, True, 50, None)
    assert len(everything.lists) == 3


async def test_list_items_by_title_with_filter_order_select(svc):
    page = await svc.list_items(
        HR_ID,
        "policies",
        top=10,
        filter="fields/Category eq 'Leave'",
        order_by="fields/Title desc",
        fields=["Title"],
        page_token=None,
    )
    assert [i.fields for i in page.items] == [
        {"id": "5", "Title": "Parental Leave Policy"},
        {"id": "1", "Title": "Annual Leave Policy"},
    ]


async def test_list_items_numeric_filter(svc):
    page = await svc.list_items(
        PROJECTS_ID,
        "Projects",
        top=10,
        filter="fields/Budget eq 45000",
        order_by=None,
        fields=None,
        page_token=None,
    )
    assert [i.id for i in page.items] == ["2"]


async def test_list_items_unsupported_filter(svc):
    with pytest.raises(InvalidInputError, match="fake backend"):
        await svc.list_items(
            HR_ID,
            "Policies",
            top=10,
            filter="startswith(fields/Title,'A')",
            order_by=None,
            fields=None,
            page_token=None,
        )


async def test_list_items_pagination_does_not_mutate_dataset(svc):
    p1 = await svc.list_items(
        HR_ID, "Policies", top=3, filter=None, order_by=None, fields=["Title"], page_token=None
    )
    p2 = await svc.list_items(
        HR_ID, "Policies", top=3, filter=None, order_by=None, fields=None, page_token=p1.next_page_token
    )
    assert len(p1.items) == 3 and len(p2.items) == 2 and p2.next_page_token is None
    assert "Status" in p2.items[0].fields  # select on page 1 did not strip the shared data


async def test_get_item_and_not_found(svc):
    item = await svc.get_item(PROJECTS_ID, "Risks", "1")
    assert item.fields["Severity"] == "High"
    with pytest.raises(NotFoundError):
        await svc.get_item(PROJECTS_ID, "Risks", "99")
    with pytest.raises(NotFoundError):
        await svc.get_item(PROJECTS_ID, "NoSuchList", "1")


def test_build_service_selects_backend():
    assert isinstance(build_service(Settings(_env_file=None)), FakeSharePointService)
    graph = build_service(
        Settings(_env_file=None, backend="graph", tenant_id="t", graph_client_id="c", graph_client_secret="s")
    )
    assert isinstance(graph, GraphSharePointService)
