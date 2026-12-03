import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_sharepoint.security import AllowlistMiddleware

pytestmark = pytest.mark.unit


def _app(**kwargs) -> TestClient:
    async def ok(request):
        return PlainTextResponse("ok")

    inner = Starlette(routes=[Route("/mcp", ok, methods=["GET", "POST"]), Route("/healthz", ok)])
    kwargs.setdefault("allowed_origins", ["https://claude.ai", "https://*.anikatechsolution.co.uk"])
    return TestClient(AllowlistMiddleware(inner, **kwargs), base_url="https://mcp.anikatechsolution.co.uk")


def test_no_origin_passes_through():
    r = _app().post("/mcp")
    assert r.status_code == 200
    assert "access-control-allow-origin" not in r.headers


def test_allowed_origin_gets_cors_headers():
    r = _app().post("/mcp", headers={"Origin": "https://portal.anikatechsolution.co.uk"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://portal.anikatechsolution.co.uk"
    assert "Mcp-Session-Id" in r.headers["access-control-expose-headers"]
    assert r.headers["vary"] == "Origin"


def test_disallowed_origin_is_403_json():
    r = _app().post("/mcp", headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403
    assert r.json() == {"error": {"code": "origin_not_allowed", "message": "Origin is not allowed"}}
    assert "access-control-allow-origin" not in r.headers


def test_preflight_for_allowed_origin():
    r = _app().options(
        "/mcp",
        headers={"Origin": "https://claude.ai", "Access-Control-Request-Method": "POST"},
    )
    assert r.status_code == 204
    assert r.headers["access-control-allow-origin"] == "https://claude.ai"
    assert "Authorization" in r.headers["access-control-allow-headers"]
    assert "POST" in r.headers["access-control-allow-methods"]


def test_preflight_for_disallowed_origin():
    r = _app().options(
        "/mcp", headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"}
    )
    assert r.status_code == 403


def test_host_allowlist_enforced_when_configured():
    client = _app(allowed_hosts=["mcp.anikatechsolution.co.uk"])
    assert client.post("/mcp").status_code == 200
    r = client.post("/mcp", headers={"Host": "rebind.evil.com"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "host_not_allowed"


def test_health_is_exempt_from_checks():
    client = _app(allowed_hosts=["mcp.anikatechsolution.co.uk"])
    assert (
        client.get("/healthz", headers={"Host": "10.0.0.5:8080", "Origin": "https://evil"}).status_code == 200
    )
