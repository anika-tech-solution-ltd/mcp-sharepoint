"""Live smoke tests against a REAL deployed server and tenant. Opt-in only.

    MCPSP_LIVE_URL=https://<service>.run.app        (base URL, no /mcp)
    MCPSP_LIVE_TOKEN=<bearer token>                 (from scripts/get_token.py)
    MCPSP_LIVE_SITE=https://<tenant>.sharepoint.com/sites/<site>   (optional)

Run with scripts/smoke-test.ps1 or: pytest -m live tests/live -v
Read-only: these tests never change anything in SharePoint.
"""

from __future__ import annotations

import itertools
import json
import os

import httpx
import pytest

pytestmark = pytest.mark.live

URL = os.environ.get("MCPSP_LIVE_URL", "").rstrip("/")
TOKEN = os.environ.get("MCPSP_LIVE_TOKEN", "")
SITE = os.environ.get("MCPSP_LIVE_SITE", "")
_ids = itertools.count(1)

if not URL:
    pytest.skip("MCPSP_LIVE_URL not set", allow_module_level=True)


def rpc(
    method: str, params: dict | None = None, *, token: str | None = TOKEN, headers=None
) -> httpx.Response:
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Mcp-Protocol-Version": "2025-06-18",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    body = {"jsonrpc": "2.0", "id": next(_ids), "method": method}
    if params is not None:
        body["params"] = params
    return httpx.post(f"{URL}/mcp", json=body, headers=h, timeout=60)


def call(tool: str, args: dict) -> dict:
    r = rpc("tools/call", {"name": tool, "arguments": args})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert not result.get("isError"), result["content"][0]["text"]
    return result["structuredContent"]


def test_health():
    r = httpx.get(f"{URL}/health", timeout=30)
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_rejects_missing_token():
    r = rpc("tools/list", token=None)
    assert r.status_code == 401
    assert "resource_metadata" in r.headers.get("www-authenticate", "")


def test_rejects_forged_token():
    assert rpc("tools/list", token="eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.").status_code == 401


def test_rejects_foreign_origin():
    assert rpc("tools/list", headers={"Origin": "https://evil.example.com"}).status_code == 403


def test_protected_resource_metadata():
    r = httpx.get(f"{URL}/.well-known/oauth-protected-resource/mcp", timeout=30)
    assert r.status_code == 200
    assert "login.microsoftonline.com" in r.json()["authorization_servers"][0]


@pytest.mark.skipif(not TOKEN, reason="MCPSP_LIVE_TOKEN not set")
def test_tools_listed():
    r = rpc("tools/list")
    assert r.status_code == 200, r.text
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert {"sharepoint_list_sites", "sharepoint_get_site", "sharepoint_list_lists"} <= names


@pytest.mark.skipif(not TOKEN, reason="MCPSP_LIVE_TOKEN not set")
def test_discovery_flow_against_tenant():
    r = rpc("tools/call", {"name": "sharepoint_list_sites", "arguments": {"top": 5}}).json()["result"]
    if r.get("isError"):
        # Site search needs a tenant-wide permission; with Sites.Selected Graph answers 403.
        assert '"accessDenied"' in r["content"][0]["text"], r["content"][0]["text"]
        assert SITE, "site search is not allowed (Sites.Selected): pass a site URL to smoke-test"
        site = SITE
    else:
        assert r["structuredContent"]["sites"], "No sites visible - check the Sites.Selected grants"
        site = SITE or r["structuredContent"]["sites"][0]["id"]
    detail = call("sharepoint_get_site", {"site": site})
    lists = call("sharepoint_list_lists", {"site": detail["id"]})
    assert lists["lists"], "site has no visible lists"
    items = call("sharepoint_list_items", {"site": detail["id"], "list": lists["lists"][0]["id"], "top": 2})
    print(json.dumps({"site": detail["web_url"], "lists": len(lists["lists"]), "items": len(items["items"])}))
