"""List writes with the records schema, through MCP: the rules the conversion funnel relies on."""

import json
import logging

import pytest
from mcp import Client

from mcp_sharepoint.config import Settings
from mcp_sharepoint.server import create_mcp_server
from mcp_sharepoint.services import FakeSharePointService

SITE = "https://contoso.sharepoint.com/sites/AnikaTechAcademy"
SECRET = "learner.secret@example.com"


@pytest.fixture
def records_mcp():
    settings = Settings(
        _env_file=None,
        list_write_enabled=True,
        list_write_sites=[SITE],
        list_write_schema_path="academy-records-schema.json",
        list_write_deletable_lists=["IdempotencyClaims", "SeatReservations"],
    )
    return create_mcp_server(settings, FakeSharePointService())


def _error(result) -> str | None:
    if not result.is_error:
        return None
    return json.loads(result.content[0].text)["error"]["code"]


async def test_errors_and_logs_never_carry_field_values(records_mcp, caplog):
    caplog.set_level(logging.DEBUG)
    async with Client(records_mcp) as client:
        ok = await client.call_tool(
            "sharepoint_create_item", {"list": "Contacts", "fields": {"EmailNormalized": SECRET}}
        )
        assert _error(ok) is None
        item = ok.structured_content
        calls = [
            (
                "sharepoint_create_item",
                {"list": "Contacts", "fields": {"EmailNormalized": SECRET}},
                "conflict",
            ),
            ("sharepoint_create_item", {"list": "Contacts", "fields": {"Status": SECRET}}, "invalidInput"),
            ("sharepoint_create_item", {"list": "Contacts", "fields": {"Author": SECRET}}, "invalidInput"),
            (
                "sharepoint_update_item",
                {
                    "list": "Contacts",
                    "item_id": item["id"],
                    "etag": '"stale,0"',
                    "fields": {"DisplayName": SECRET},
                },
                "preconditionFailed",
            ),
            ("sharepoint_delete_item", {"list": "Contacts", "item_id": item["id"]}, "forbidden"),
        ]
        texts = []
        for tool, args, code in calls:
            result = await client.call_tool(tool, args)
            assert _error(result) == code, (tool, args)
            texts.append(result.content[0].text)
    assert SECRET not in "".join(texts)
    assert SECRET not in caplog.text
    assert not [r for r in caplog.records if SECRET in json.dumps(r.__dict__, default=str)]


async def test_written_items_are_readable_with_their_etag(records_mcp):
    async with Client(records_mcp) as client:
        created = await client.call_tool(
            "sharepoint_create_item", {"list": "IdempotencyClaims", "fields": {"ClaimKey": "k1"}}
        )
        claim = created.structured_content
        found = await client.call_tool(
            "sharepoint_list_items",
            {"site": SITE, "list": "IdempotencyClaims", "filter": "fields/ClaimKey eq 'k1'"},
        )
        assert found.structured_content["items"][0]["etag"] == claim["etag"]
        got = await client.call_tool(
            "sharepoint_get_item", {"site": SITE, "list": "IdempotencyClaims", "item_id": claim["id"]}
        )
        assert got.structured_content["etag"] == claim["etag"]
        deleted = await client.call_tool(
            "sharepoint_delete_item",
            {"list": "IdempotencyClaims", "item_id": claim["id"], "etag": claim["etag"]},
        )
        assert deleted.structured_content["deleted"] is True
