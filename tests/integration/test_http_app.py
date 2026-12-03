"""The assembled ASGI app over HTTP: auth, domain allowlists, health, console, OAuth metadata."""

import json
import logging

import pytest
from starlette.testclient import TestClient

from mcp_sharepoint.server import create_app
from tests.helpers import ALLOWED_DOMAIN, AUDIENCE, TENANT_ID, make_verifier
from tests.integration.conftest import PUBLIC_URL, McpHttp, secured_settings

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("path", ["/health", "/healthz"])
def test_health_is_public(secured_http, path):
    # Cloud Run's front end swallows /healthz, so /health is the path used there.
    r = secured_http.client.get(path)
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_open_mode_initialize_and_list(open_http):
    assert open_http.initialize().status_code == 200
    tools = open_http.post("tools/list").json()["result"]["tools"]
    assert len(tools) == 5


def test_authenticated_user_from_allowed_domain_can_call_tools(secured_http):
    assert secured_http.initialize().status_code == 200
    result = secured_http.call("sharepoint_get_site", {"site": "root"})
    assert result.get("isError") is not True
    assert result["structuredContent"]["display_name"] == "Contoso Intranet"


def test_missing_token_gets_401_with_resource_metadata(secured_http):
    r = secured_http.initialize(token=None)
    assert r.status_code == 401
    challenge = r.headers["www-authenticate"]
    assert challenge.startswith("Bearer")
    assert f"{PUBLIC_URL}/.well-known/oauth-protected-resource/mcp" in challenge


def test_user_from_other_domain_is_rejected(secured_http, token_factory):
    bad = token_factory.user_token(preferred_username="someone@gmail.com")
    assert secured_http.initialize(token=bad).status_code == 401


def test_automation_app_token_accepted(secured_http, token_factory):
    result = secured_http.call("sharepoint_list_sites", {}, token=token_factory.app_token())
    assert len(result["structuredContent"]["sites"]) == 3


def test_protected_resource_metadata_points_at_entra(secured_http):
    r = secured_http.client.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 200
    meta = r.json()
    assert meta["resource"] == f"{PUBLIC_URL}/mcp"
    assert meta["authorization_servers"] == [f"https://login.microsoftonline.com/{TENANT_ID}/v2.0"]
    assert meta["scopes_supported"] == [f"{AUDIENCE}/access_as_user"]


def test_disallowed_browser_origin_blocked_before_auth(secured_http):
    r = secured_http.initialize(headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "origin_not_allowed"


def test_allowed_browser_origin_gets_cors(secured_http):
    r = secured_http.initialize(headers={"Origin": "https://claude.ai"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://claude.ai"


def test_own_public_origin_is_allowed_for_console(secured_http):
    r = secured_http.initialize(headers={"Origin": PUBLIC_URL})
    assert r.status_code == 200


def test_unknown_host_rejected(secured_http):
    r = secured_http.initialize(headers={"Host": "rebound.evil.com"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "host_not_allowed"


def test_console_pages_served_with_csp(secured_http):
    r = secured_http.client.get("/console/")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    info = secured_http.client.get("/console/api/info").json()
    assert info["config"]["allowed_email_domains"] == [ALLOWED_DOMAIN]
    assert "graph_client_secret" not in json.dumps(info)


def test_console_disabled(token_factory):
    app = create_app(secured_settings(enable_console=False), token_verifier=make_verifier(token_factory))
    with TestClient(app, base_url=PUBLIC_URL) as client:
        assert client.get("/console/").status_code in (401, 404)
        assert client.get("/console/api/info").status_code in (401, 404)


def test_audit_log_has_authenticated_caller(secured_http, caplog):
    caplog.set_level(logging.INFO, logger="mcp_sharepoint.audit")
    secured_http.call("sharepoint_get_site", {"site": "root"})
    record = next(r for r in caplog.records if getattr(r, "event", None) == "tool_call")
    assert record.caller["kind"] == "user"
    assert record.caller["name"] == f"arvind@{ALLOWED_DOMAIN}"


def test_mcp_http_helper_sanity(open_http):
    assert isinstance(open_http, McpHttp)
