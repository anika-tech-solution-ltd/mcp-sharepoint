import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from mcp_sharepoint.cli import app
from mcp_sharepoint.config import Settings
from mcp_sharepoint.graph import (
    GraphClient,
    GraphError,
    InvalidInputError,
    NotFoundError,
    StaticTokenProvider,
)
from mcp_sharepoint.graph.errors import ConflictError, ForbiddenError, PreconditionFailedError
from mcp_sharepoint.services.list_write import (
    FakeListStore,
    GraphListStore,
    ListWriteService,
    build_list_write_service,
    validate_fields,
)

pytestmark = pytest.mark.unit

G = "https://graph.microsoft.com/v1.0"
SITE = "https://anikatech.sharepoint.com/sites/AnikaTechAcademy"
SITE_ID = "anikatech.sharepoint.com,1111,2222"
ITEMS = f"{G}/sites/{SITE_ID}/lists/Registrations/items"


# --- field validation ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fields",
    [
        {"Title": "Asha", "Count": 3, "Score": 4.5, "Paid": True, "Notes": None},
        {"Tags": ["a", "b"], "Tags@odata.type": "Collection(Edm.String)"},
        {"CourseLookupId": 7},
        {"CoursesLookupId": [1, 2], "CoursesLookupId@odata.type": "Collection(Edm.Int32)"},
        {"Start": "2026-12-02T10:00:00Z"},
    ],
)
def test_valid_fields(fields):
    assert validate_fields(fields) == fields


@pytest.mark.parametrize(
    ("fields", "match"),
    [
        ({}, "non-empty"),
        (None, "non-empty"),
        ({"Bad Name": 1}, "internal name"),
        ({"fields/Title": 1}, "internal name"),
        ({"Title@odata.bind": "x"}, "internal name"),
        ({"Tags@odata.type": "Edm.String"}, "Collection"),
        ({"Nested": {"a": 1}}, "nested"),
        ({"Multi": [{"a": 1}]}, "list may only"),
        ({"Long": "x" * 70_000}, "longer than"),
        ({f"F{i}": i for i in range(101)}, "at most"),
    ],
)
def test_invalid_fields(fields, match):
    with pytest.raises(InvalidInputError, match=match):
        validate_fields(fields)


# --- service rules ---------------------------------------------------------------------------
OTHER = "https://anikatech.sharepoint.com/sites/Other"


@pytest.fixture
def fake():
    sites = [SITE, OTHER]
    return ListWriteService(FakeListStore(sites), sites, deletable_lists=["Registrations"])


async def test_create_update_delete_round_trip(fake):
    item = await fake.create_item(None, "Registrations", {"Title": "Asha", "Email": "a@example.com"})
    assert item.id == "1" and item.fields["Email"] == "a@example.com" and item.etag
    updated = await fake.update_item(SITE + "/", "registrations", "1", {"Status": "Paid"}, item.etag)
    assert updated.fields == {"Title": "Asha", "Email": "a@example.com", "Status": "Paid", "id": "1"}
    assert updated.etag and updated.etag != item.etag  # a new version
    with pytest.raises(PreconditionFailedError):  # stale etag
        await fake.update_item(None, "Registrations", "1", {"Status": "x"}, item.etag)
    with pytest.raises(PreconditionFailedError):
        await fake.delete_item(None, "Registrations", "1", item.etag)
    assert (await fake.delete_item(SITE.upper(), "Registrations", "1", updated.etag)).deleted is True
    again = await fake.delete_item(SITE, "Registrations", "1")
    assert again.deleted is False and again.site_url == SITE  # idempotent


async def test_update_needs_an_etag(fake):
    item = await fake.create_item(None, "Registrations", {"Title": "Asha"})
    for etag in (None, "", "x" * 201, "a\nb"):
        with pytest.raises(InvalidInputError, match="etag"):
            await fake.update_item(None, "Registrations", item.id, {"Title": "B"}, etag)


async def test_deletes_only_in_deletable_lists_before_any_call(fake):
    item = await fake.create_item(None, "Enrolments", {"Title": "x"})
    with pytest.raises(ForbiddenError, match="Deletable lists: Registrations"):
        await fake.delete_item(None, "Enrolments", item.id)
    none = ListWriteService(FakeListStore([SITE]), [SITE])  # default: no deletes at all
    with pytest.raises(ForbiddenError, match="none"):
        await none.delete_item(None, "Registrations", "1")


async def test_writes_show_up_in_the_shared_fake_read_backend():
    from mcp_sharepoint.services import FakeSharePointService

    read = FakeSharePointService()
    writer = ListWriteService(FakeListStore([SITE], read=read), [SITE])
    item = await writer.create_item(None, "Registrations", {"Title": "Asha", "Email": "a@b.com"})
    page = await read.list_items(
        SITE,
        "Registrations",
        top=10,
        filter="fields/Email eq 'a@b.com'",
        order_by=None,
        fields=None,
        page_token=None,
    )
    assert [i.id for i in page.items] == [item.id] and page.items[0].etag == item.etag
    sites = await read.list_sites("*", 50, None)
    assert "AnikaTechAcademy" in [s.name for s in sites.sites]


async def test_only_configured_sites_are_writable(fake):
    with pytest.raises(InvalidInputError, match="not enabled for that site"):
        await fake.create_item(
            "https://anikatech.sharepoint.com/sites/CourseCatalog", "Registrations", {"Title": "x"}
        )


@pytest.mark.parametrize("bad", ["../x", "a/b", "x?y", ""])
async def test_list_and_item_ids_are_validated(fake, bad):
    with pytest.raises(InvalidInputError):
        await fake.create_item(None, bad, {"Title": "x"})
    with pytest.raises(InvalidInputError):
        await fake.update_item(None, "Registrations", bad or "1a", {"Title": "x"}, "e")


async def test_unknown_list_and_item_are_not_found(fake):
    with pytest.raises(NotFoundError):
        await fake.create_item(None, "Nope", {"Title": "x"})
    with pytest.raises(NotFoundError):
        await fake.update_item(None, "Registrations", "99", {"Title": "x"}, "e")


def test_service_needs_a_site():
    with pytest.raises(ValueError, match="at least one"):
        ListWriteService(FakeListStore([]), [])


# --- Graph store ---------------------------------------------------------------------------------
@pytest.fixture
async def graph_service():
    graph = GraphClient(StaticTokenProvider(), base_url=G, max_retries=2, backoff_base=0)
    yield ListWriteService(GraphListStore(graph), [SITE], deletable_lists=["Registrations"])
    await graph.aclose()


def _site_route():
    return respx.get(f"{G}/sites/anikatech.sharepoint.com:/sites/AnikaTechAcademy").mock(
        return_value=httpx.Response(200, json={"id": SITE_ID})
    )


RAW = {
    "id": "5",
    "eTag": '"guid,2"',
    "webUrl": f"{SITE}/Lists/Registrations/5_.000",
    "createdBy": {"application": {"displayName": "AnikaTech MCP Registration"}},
    "fields": {"@odata.etag": "x", "Title": "Asha", "id": "5"},
}


@respx.mock
async def test_graph_create_posts_fields_and_caches_site_id(graph_service):
    site = _site_route()
    create = respx.post(ITEMS).mock(return_value=httpx.Response(201, json=RAW))
    item = await graph_service.create_item(SITE, "Registrations", {"Title": "Asha"})
    await graph_service.create_item(SITE, "Registrations", {"Title": "Ben"})
    assert item.id == "5" and item.fields == {"Title": "Asha", "id": "5"} and item.etag == '"guid,2"'
    assert item.created_by == "AnikaTech MCP Registration"
    assert json.loads(create.calls[0].request.content) == {"fields": {"Title": "Asha"}}
    assert site.call_count == 1


@respx.mock
async def test_graph_create_is_not_retried_after_a_server_error(graph_service):
    _site_route()
    create = respx.post(ITEMS).mock(return_value=httpx.Response(503))
    with pytest.raises(GraphError):
        await graph_service.create_item(None, "Registrations", {"Title": "Asha"})
    assert create.call_count == 1  # the item may exist: never risk a duplicate


@respx.mock
async def test_graph_create_is_retried_when_throttled(graph_service):
    _site_route()
    create = respx.post(ITEMS).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(201, json=RAW)]
    )
    assert (await graph_service.create_item(None, "Registrations", {"Title": "Asha"})).id == "5"
    assert create.call_count == 2


@respx.mock
async def test_graph_update_patches_fields_then_reads_item(graph_service):
    _site_route()
    patch = respx.patch(f"{ITEMS}/5/fields").mock(return_value=httpx.Response(200, json={"Status": "Paid"}))
    get = respx.get(f"{ITEMS}/5").mock(return_value=httpx.Response(200, json=RAW))
    item = await graph_service.update_item(None, "Registrations", "5", {"Status": "Paid"}, '"guid,1"')
    assert json.loads(patch.calls.last.request.content) == {"Status": "Paid"}
    assert patch.calls.last.request.headers["If-Match"] == '"guid,1"'
    assert get.calls.last.request.url.params["$expand"] == "fields" and item.etag == '"guid,2"'


PRECONDITION = {"error": {"code": "resourceModified", "message": "The resource has changed"}}
DUPLICATE = {
    "error": {
        "code": "invalidRequest",
        "message": "One or more fields with unique constraints already has the provided value.",
    }
}


@respx.mock
async def test_graph_stale_etag_is_precondition_failed_and_not_retried(graph_service):
    _site_route()
    patch = respx.patch(f"{ITEMS}/5/fields").mock(return_value=httpx.Response(412, json=PRECONDITION))
    with pytest.raises(PreconditionFailedError) as err:
        await graph_service.update_item(None, "Registrations", "5", {"Status": "x"}, '"guid,1"')
    assert err.value.code == "preconditionFailed" and err.value.status == 412
    assert patch.call_count == 1


@respx.mock
async def test_graph_conditional_update_is_not_retried_after_a_server_error(graph_service):
    _site_route()
    patch = respx.patch(f"{ITEMS}/5/fields").mock(return_value=httpx.Response(503))
    with pytest.raises(GraphError):
        await graph_service.update_item(None, "Registrations", "5", {"Status": "x"}, '"guid,1"')
    assert patch.call_count == 1  # it may have been applied: a retry would report a false 412


@respx.mock
async def test_graph_duplicate_in_unique_column_is_conflict_and_not_retried(graph_service):
    _site_route()
    create = respx.post(ITEMS).mock(return_value=httpx.Response(400, json=DUPLICATE))
    with pytest.raises(ConflictError) as err:
        await graph_service.create_item(None, "Registrations", {"Title": "k"})
    assert (err.value.code, err.value.status, create.call_count) == ("conflict", 409, 1)


@respx.mock
async def test_graph_other_bad_requests_do_not_echo_values(graph_service):
    _site_route()
    respx.post(ITEMS).mock(
        return_value=httpx.Response(
            400, json={"error": {"code": "invalidRequest", "message": "Bad value 'secret@example.com'"}}
        )
    )
    with pytest.raises(GraphError) as err:
        await graph_service.create_item(None, "Registrations", {"Title": "secret@example.com"})
    assert err.value.code == "invalidInput" and "secret" not in err.value.message


@respx.mock
async def test_graph_delete_reports_missing_items_and_sends_the_etag(graph_service):
    _site_route()
    delete = respx.delete(f"{ITEMS}/5").mock(
        side_effect=[httpx.Response(412, json=PRECONDITION), httpx.Response(204), httpx.Response(404)]
    )
    with pytest.raises(PreconditionFailedError):
        await graph_service.delete_item(None, "Registrations", "5", '"guid,1"')
    assert delete.calls.last.request.headers["If-Match"] == '"guid,1"'
    assert (await graph_service.delete_item(None, "Registrations", "5")).deleted is True
    assert "If-Match" not in delete.calls.last.request.headers
    assert (await graph_service.delete_item(None, "Registrations", "5")).deleted is False


@respx.mock
async def test_graph_throttling_that_persists_is_reported_as_throttled(graph_service):
    _site_route()
    respx.post(ITEMS).mock(return_value=httpx.Response(429, headers={"Retry-After": "0"}))
    with pytest.raises(GraphError) as err:
        await graph_service.create_item(None, "Registrations", {"Title": "x"})
    assert (err.value.code, err.value.status) == ("throttled", 429)


@respx.mock
async def test_graph_permission_errors_surface(graph_service):
    _site_route()
    respx.post(ITEMS).mock(
        return_value=httpx.Response(403, json={"error": {"code": "accessDenied", "message": "Access denied"}})
    )
    with pytest.raises(GraphError) as err:
        await graph_service.create_item(None, "Registrations", {"Title": "x"})
    assert err.value.status == 403 and err.value.code == "accessDenied"


@respx.mock
async def test_graph_list_names_skips_hidden_lists_and_libraries():
    graph = GraphClient(StaticTokenProvider(), base_url=G, max_retries=0)
    store = GraphListStore(graph)
    _site_route()
    respx.get(f"{G}/sites/{SITE_ID}/lists").mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {"displayName": "Registrations", "list": {"template": "genericList"}},
                    {"displayName": "Documents", "list": {"template": "documentLibrary"}},
                    {"displayName": "Hidden", "list": {"template": "genericList", "hidden": True}},
                    {"displayName": "Courses", "list": {"template": "genericList"}},
                ]
            },
        )
    )
    assert await store.list_names(SITE) == ["Courses", "Registrations"]
    await store.aclose()


async def test_writes_refuse_absolute_urls():
    graph = GraphClient(StaticTokenProvider(), base_url=G)
    for call in (graph.patch("https://evil.example/x", json={}), graph.delete("https://evil.example/x")):
        with pytest.raises(InvalidInputError):
            await call
    await graph.aclose()


# --- config + wiring -----------------------------------------------------------------------------
PEM = "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n"


def test_config_requires_sites_and_write_app():
    with pytest.raises(ValueError, match="LIST_WRITE_SITES is required"):
        Settings(_env_file=None, list_write_enabled=True)
    with pytest.raises(ValueError, match="list write site must be"):
        Settings(_env_file=None, list_write_enabled=True, list_write_sites="https://evil.example/sites/x")
    with pytest.raises(ValueError) as err:
        Settings(
            _env_file=None,
            backend="graph",
            tenant_id="t",
            graph_client_id="read",
            graph_client_secret="s",
            list_write_enabled=True,
            list_write_sites=SITE,
        )
    assert "REGISTRATION_CLIENT_ID" in str(err.value) and "certificate" in str(err.value)
    with pytest.raises(ValueError, match="must not be the read app"):
        Settings(
            _env_file=None,
            backend="graph",
            tenant_id="t",
            graph_client_id="read",
            graph_client_secret="s",
            registration_client_id="read",
            registration_client_certificate_pem=PEM,
            list_write_enabled=True,
            list_write_sites=SITE,
        )


def test_config_normalises_sites_and_summary():
    s = Settings(_env_file=None, list_write_enabled=True, list_write_sites=f"{SITE}/, {SITE.lower()}")
    assert s.list_write_site_urls == [SITE]
    assert s.public_summary()["list_write_sites"] == [SITE]
    assert Settings(_env_file=None).public_summary()["list_write_sites"] == []


def test_build_uses_graph_store_with_write_app_certificate(monkeypatch):
    from mcp_sharepoint.services import list_write

    seen = {}

    class Provider:
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setattr(list_write, "MsalTokenProvider", Provider)
    settings = Settings(
        _env_file=None,
        backend="graph",
        tenant_id="t",
        graph_client_id="read",
        graph_client_secret="s",
        registration_client_id="write",
        registration_client_certificate_pem=PEM,
        list_write_enabled=True,
        list_write_sites=SITE,
    )
    service = build_list_write_service(settings)
    assert isinstance(service.store, GraphListStore) and service.sites == [SITE]
    assert seen["client_id"] == "write" and seen["certificate_pem"] == PEM


def test_check_list_write_cli(monkeypatch):
    assert CliRunner().invoke(app, ["check-list-write"]).exit_code == 2  # not enabled
    monkeypatch.setenv("MCPSP_LIST_WRITE_ENABLED", "true")
    monkeypatch.setenv("MCPSP_LIST_WRITE_SITES", SITE)
    result = CliRunner().invoke(app, ["check-list-write"])
    assert result.exit_code == 0, result.output
    assert "PASS" in result.output and "Registrations" in result.output and "no write test" in result.output
    result = CliRunner().invoke(app, ["check-list-write", "--list", "Registrations"])
    assert result.exit_code == 0, result.output
    assert "created item 1" in result.output and "deleted test item 1" in result.output
    assert "stale etag -> preconditionFailed" in result.output
    result = CliRunner().invoke(app, ["check-list-write", "--list", "Missing"])
    assert result.exit_code == 1 and "FAIL" in result.output


def test_check_list_write_cli_fails_when_no_lists_are_visible(monkeypatch):
    from mcp_sharepoint.services import list_write

    monkeypatch.setattr(list_write.FakeListStore, "list_names", lambda self, site, **kw: _empty())
    monkeypatch.setenv("MCPSP_LIST_WRITE_ENABLED", "true")
    monkeypatch.setenv("MCPSP_LIST_WRITE_SITES", SITE)
    result = CliRunner().invoke(app, ["check-list-write"])
    assert result.exit_code == 1 and "no grant" in result.output


async def _empty() -> list[str]:
    return []
