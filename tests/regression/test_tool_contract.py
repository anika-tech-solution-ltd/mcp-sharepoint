"""Contract snapshot: the exact tool surface MCP clients see.

Fails when any tool is added, removed or renamed, or when its description, input schema,
output schema or annotations change. If the change is intentional, regenerate with:

    scripts/update-snapshots.ps1      (Windows)
    scripts/update-snapshots.sh       (Linux/macOS)

and commit the snapshot diff together with the code change, so reviewers see the contract
change explicitly. Removing/renaming tools or required arguments is a BREAKING change for
clients - bump the minor version and call it out in CHANGELOG.md.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from mcp import Client

SNAPSHOT = Path(__file__).parent / "snapshots" / "tools_contract.json"


async def _current_contract(server) -> dict:
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        info = client.server_info
    return {
        "server": {"name": info.name if info else None},
        "tools": [
            {
                "name": t.name,
                "title": t.title,
                "description": t.description,
                "annotations": t.annotations.model_dump(mode="json", by_alias=True, exclude_none=True)
                if t.annotations
                else None,
                "input_schema": t.input_schema,
                "output_schema": t.output_schema,
            }
            for t in sorted(tools, key=lambda t: t.name)
        ],
    }


async def test_tool_contract_matches_snapshot(fake_mcp, update_snapshots):
    current = json.dumps(await _current_contract(fake_mcp), indent=2, sort_keys=True) + "\n"
    if update_snapshots or not SNAPSHOT.exists():
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(current, encoding="utf-8", newline="\n")
        return
    expected = SNAPSHOT.read_text(encoding="utf-8")
    if current != expected:
        diff = "".join(
            difflib.unified_diff(
                expected.splitlines(keepends=True),
                current.splitlines(keepends=True),
                fromfile="snapshot",
                tofile="current",
            )
        )
        raise AssertionError(
            "MCP tool contract changed. If intentional, run scripts/update-snapshots and commit.\n" + diff
        )


READ_ONLY_REGISTRATION_TOOLS = {"registration_find_guest"}
LIST_WRITE_TOOLS = {"sharepoint_create_item", "sharepoint_update_item", "sharepoint_delete_item"}
DESTRUCTIVE_TOOLS = {"registration_revoke_site_access", "sharepoint_update_item", "sharepoint_delete_item"}
# Creating an item twice creates two items; clients must not retry it blindly. A repeated update
# with the same etag fails (preconditionFailed) once the first one succeeded.
NOT_IDEMPOTENT_TOOLS = {"sharepoint_create_item", "sharepoint_update_item"}


async def test_annotations_tell_clients_which_tools_write(fake_mcp):
    contract = await _current_contract(fake_mcp)
    names = {t["name"] for t in contract["tools"]}
    assert names >= LIST_WRITE_TOOLS
    for tool in contract["tools"]:
        name, ann = tool["name"], tool["annotations"]
        read_only = (
            name.startswith("sharepoint_") and name not in LIST_WRITE_TOOLS
        ) or name in READ_ONLY_REGISTRATION_TOOLS
        assert ann["readOnlyHint"] is read_only, name
        assert ann["destructiveHint"] is (name in DESTRUCTIVE_TOOLS), name
        assert ann["idempotentHint"] is (name not in NOT_IDEMPOTENT_TOOLS), name


async def test_registration_tools_are_absent_unless_enabled():
    from mcp_sharepoint.config import Settings
    from mcp_sharepoint.server import create_mcp_server
    from mcp_sharepoint.services import FakeSharePointService

    contract = await _current_contract(create_mcp_server(Settings(_env_file=None), FakeSharePointService()))
    names = {t["name"] for t in contract["tools"]}
    assert all(n.startswith("sharepoint_") for n in names)
    assert not names & LIST_WRITE_TOOLS, "list write tools must be off by default"
    assert all(t["annotations"]["readOnlyHint"] for t in contract["tools"])


async def test_tool_names_follow_convention(fake_mcp):
    contract = await _current_contract(fake_mcp)
    for tool in contract["tools"]:
        assert tool["name"].startswith(("sharepoint_", "registration_")), tool["name"]
        assert tool["name"] == tool["name"].lower()
        assert len(tool["description"]) >= 20, f"{tool['name']} needs a useful description"
