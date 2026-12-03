"""Data-driven end-to-end scenarios.

Every ``scenarios/*.json`` file is a list of steps run through the real MCP client against
the fake backend. A step is::

    {
      "name": "what this checks",
      "tool": "sharepoint_list_items",
      "args": {"site": "...", "list": "Policies"},
      "expect": {
        "is_error": false,                      # default false
        "error_code": "itemNotFound",           # when is_error is true
        "equals":   {"items.0.fields.Title": "Annual Leave Policy"},
        "length":   {"items": 2},
        "contains": {"lists.*.display_name": "Policies"},
        "absent":   ["next_page_token"]
      },
      "save": {"site_id": "sites.0.id"}          # values for later steps: "{site_id}"
    }

To add regression coverage for a new tool: add a JSON file here. No Python needed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

SCENARIO_DIR = Path(__file__).parent / "scenarios"
SCENARIOS = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(SCENARIO_DIR.glob("*.json"))}


def resolve(data: Any, path: str) -> list[Any]:
    """Tiny path language: dotted keys, numeric indexes and '*' wildcards."""
    current = [data]
    for part in path.split("."):
        nxt: list[Any] = []
        for value in current:
            if part == "*" and isinstance(value, list):
                nxt.extend(value)
            elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                nxt.append(value[int(part)])
            elif isinstance(value, dict) and part in value:
                nxt.append(value[part])
        current = nxt
    return current


def substitute(value: Any, saved: dict[str, Any]) -> Any:
    if isinstance(value, str):
        full = re.fullmatch(r"\{(\w+)\}", value)
        if full:
            return saved[full.group(1)]
        return re.sub(r"\{(\w+)\}", lambda m: str(saved[m.group(1)]), value)
    if isinstance(value, dict):
        return {k: substitute(v, saved) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, saved) for v in value]
    return value


def check_step(step: dict[str, Any], result) -> dict[str, Any]:
    expect = step.get("expect", {})
    label = step["name"]
    assert result.is_error is expect.get("is_error", False), f"{label}: {result.content[0].text[:300]}"
    if result.is_error:
        payload = json.loads(result.content[0].text)
        if "error_code" in expect:
            assert payload["error"]["code"] == expect["error_code"], f"{label}: {payload}"
        return payload
    data = result.structured_content
    for path, wanted in expect.get("equals", {}).items():
        assert resolve(data, path) == [wanted], f"{label}: {path} = {resolve(data, path)}, want {wanted!r}"
    for path, n in expect.get("length", {}).items():
        found = resolve(data, path)
        assert found and len(found[0]) == n, f"{label}: len({path}) = {found and len(found[0])}, want {n}"
    for path, wanted in expect.get("contains", {}).items():
        assert wanted in resolve(data, path), f"{label}: {wanted!r} not in {path}"
    for path in expect.get("absent", []):
        assert resolve(data, path) in ([], [None]), f"{label}: {path} should be absent"
    return data


@pytest.mark.parametrize("name", SCENARIOS)
async def test_scenario(fake_mcp, name: str):
    steps = SCENARIOS[name]
    saved: dict[str, Any] = {}
    async with Client(fake_mcp) as client:
        for step in steps:
            result = await client.call_tool(step["tool"], substitute(step.get("args", {}), saved))
            data = check_step({**step, "expect": substitute(step.get("expect", {}), saved)}, result)
            for name, path in step.get("save", {}).items():
                values = resolve(data, path)
                assert values, f"{step['name']}: nothing at {path} to save as {name}"
                saved[name] = values[0]


def test_scenarios_exist_for_every_tool(fake_mcp):
    import anyio

    async def names():
        async with Client(fake_mcp) as client:
            return {t.name for t in (await client.list_tools()).tools}

    covered = {step["tool"] for steps in SCENARIOS.values() for step in steps}
    missing = anyio.run(names) - covered
    assert not missing, f"Add a regression scenario for: {sorted(missing)}"
