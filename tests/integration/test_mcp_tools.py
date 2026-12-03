"""Tools exercised through the real MCP client/server protocol (in-process transport)."""

import json

import httpx
import pytest
import respx
from mcp import Client

from mcp_sharepoint.config import Settings
from mcp_sharepoint.graph import GraphClient, StaticTokenProvider
from mcp_sharepoint.server import create_mcp_server
from mcp_sharepoint.services import FakeSharePointService, GraphSharePointService
from mcp_sharepoint.services.fake_service import HR_ID
from tests.helpers import GRAPH, HR_SITE_ID, graph_fixture

pytestmark = pytest.mark.integration

TOOLS = {
    "sharepoint_list_sites",
    "sharepoint_get_site",
    "sharepoint_list_lists",
    "sharepoint_list_items",
    "sharepoint_get_item",
}


@pytest.fixture
def fake_server():
    return create_mcp_server(Settings(_env_file=None), FakeSharePointService())


async def test_lists_mvp_tools_with_read_only_annotations(fake_server):
    async with Client(fake_server) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    for tool in tools:
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.output_schema is not None, tool.name
        assert tool.description


async def test_server_instructions_present(fake_server):
    async with Client(fake_server) as client:
        assert "sharepoint_list_sites" in (client.instructions or "")


async def test_full_discovery_flow(fake_server):
    async with Client(fake_server) as client:
        sites = (await client.call_tool("sharepoint_list_sites", {"search": "human"})).structured_content
        site_id = sites["sites"][0]["id"]
        assert site_id == HR_ID

        lists = (await client.call_tool("sharepoint_list_lists", {"site": site_id})).structured_content
        assert [x["display_name"] for x in lists["lists"]] == ["Policies", "Documents"]

        items = (
            await client.call_tool(
                "sharepoint_list_items",
                {"site": site_id, "list": "Policies", "filter": "fields/Status eq 'Draft'"},
            )
        ).structured_content
        assert [i["fields"]["Title"] for i in items["items"]] == ["Expenses Policy"]

        item = await client.call_tool(
            "sharepoint_get_item", {"site": site_id, "list": "Policies", "item_id": items["items"][0]["id"]}
        )
        assert item.is_error is False
        assert item.structured_content["fields"]["Category"] == "Finance"
        # Text content mirrors structured content for clients that only read text
        assert json.loads(item.content[0].text) == item.structured_content


async def test_pagination_round_trip(fake_server):
    async with Client(fake_server) as client:
        first = (await client.call_tool("sharepoint_list_sites", {"top": 2})).structured_content
        second = (
            await client.call_tool(
                "sharepoint_list_sites", {"top": 2, "page_token": first["next_page_token"]}
            )
        ).structured_content
    names = [s["name"] for s in first["sites"] + second["sites"]]
    assert names == ["root", "hr", "projects"]
    assert second.get("next_page_token") is None


@pytest.mark.parametrize(
    ("tool", "args", "code"),
    [
        ("sharepoint_get_site", {"site": "https://contoso.sharepoint.com/sites/missing"}, "itemNotFound"),
        ("sharepoint_get_site", {"site": "https://evil.com/sites/x"}, "invalidInput"),
        ("sharepoint_list_lists", {"site": "../../me"}, "invalidInput"),
        ("sharepoint_get_item", {"site": "root", "list": "Announcements", "item_id": "999"}, "itemNotFound"),
        ("sharepoint_list_sites", {"page_token": "https://attacker.example/x"}, "invalidInput"),
    ],
)
async def test_errors_use_standard_payload(fake_server, tool, args, code):
    async with Client(fake_server) as client:
        result = await client.call_tool(tool, args)
    assert result.is_error is True
    payload = json.loads(result.content[0].text)
    assert payload["error"]["code"] == code
    assert set(payload["error"]) == {"code", "message", "status", "request_id"}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("sharepoint_list_sites", {"top": 0}),
        ("sharepoint_list_sites", {"top": 10_000}),
        ("sharepoint_get_item", {"site": "root", "list": "x", "item_id": "abc"}),
        ("sharepoint_get_site", {}),
        ("sharepoint_get_site", {"site": ""}),
    ],
)
async def test_schema_validation_rejects_bad_arguments(fake_server, tool, args):
    async with Client(fake_server) as client:
        result = await client.call_tool(tool, args)
    assert result.is_error is True


async def test_unexpected_exceptions_do_not_leak_details():
    class Exploding(FakeSharePointService):
        async def get_site(self, site):
            raise RuntimeError("db password is hunter2")

    server = create_mcp_server(Settings(_env_file=None), Exploding())
    async with Client(server) as client:
        result = await client.call_tool("sharepoint_get_site", {"site": "root"})
    assert result.is_error is True
    text = result.content[0].text
    assert "hunter2" not in text
    assert json.loads(text)["error"]["code"] == "internalError"


@respx.mock
async def test_graph_backend_through_mcp_protocol():
    respx.get(f"{GRAPH}/sites/{HR_SITE_ID}/lists/Policies/items").mock(
        return_value=httpx.Response(200, json=graph_fixture("items_policies"))
    )
    service = GraphSharePointService(GraphClient(StaticTokenProvider(), base_url=GRAPH, max_retries=0))
    server = create_mcp_server(Settings(_env_file=None), service)
    async with Client(server) as client:
        result = await client.call_tool("sharepoint_list_items", {"site": HR_SITE_ID, "list": "Policies"})
    assert result.is_error is False
    assert [i["fields"]["Title"] for i in result.structured_content["items"]] == [
        "Annual Leave Policy",
        "Remote Working Policy",
    ]
    assert result.structured_content["next_page_token"].startswith(GRAPH)


async def test_audit_log_records_caller_tool_and_outcome(fake_server, caplog):
    caplog.set_level("INFO", logger="mcp_sharepoint.audit")
    async with Client(fake_server) as client:
        await client.call_tool("sharepoint_get_site", {"site": "root"})
        await client.call_tool("sharepoint_get_site", {"site": "https://contoso.sharepoint.com/sites/zzz"})
    records = [r for r in caplog.records if getattr(r, "event", None) == "tool_call"]
    assert [(r.tool, r.outcome) for r in records] == [
        ("sharepoint_get_site", "success"),
        ("sharepoint_get_site", "itemNotFound"),
    ]
    assert records[0].caller["kind"] == "anonymous"
    assert records[0].arguments == {"site": "root"}
    assert records[0].duration_ms >= 0
