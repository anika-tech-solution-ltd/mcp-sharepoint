"""Who may call the registration (write) tools, on a production-shaped app.

Server access rules still apply (allowed domain / allowlisted app); on top of that the token must
carry the registration app role. Add a row for every new rule or bypass considered.
"""

from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from mcp_sharepoint.server import create_app
from tests.helpers import TokenFactory, make_verifier
from tests.integration.conftest import PUBLIC_URL, McpHttp, secured_settings
from tests.regression.conftest import CATALOG

FACTORY = TokenFactory()
ROLE = "Registration.Manage"

TOKENS = {
    "staff-with-role": FACTORY.user_token(roles=[ROLE]),
    "staff-without-role": FACTORY.user_token(),
    "staff-other-role": FACTORY.user_token(roles=["Registration.Read"]),
    "staff-role-wrong-case": FACTORY.user_token(roles=["registration.manage"]),
    "app-with-role": FACTORY.app_token(roles=["MCP.Access", ROLE]),
    "app-access-only": FACTORY.app_token(roles=["MCP.Access"]),
    "app-registration-only": FACTORY.app_token(roles=[ROLE]),  # lacks MCP.Access: rejected at the door
    "outsider-with-role": FACTORY.user_token(preferred_username="eve@gmail.com", roles=[ROLE]),
}

# (case, token, expected): "ok", "forbidden" (tool error) or "http401"
MATRIX = [
    ("staff user assigned the role", "staff-with-role", "ok"),
    ("staff user without the role", "staff-without-role", "forbidden"),
    ("staff user with a different role", "staff-other-role", "forbidden"),
    ("role names are exact (case-sensitive)", "staff-role-wrong-case", "forbidden"),
    ("automation app with both roles", "app-with-role", "ok"),
    ("automation app with server access only", "app-access-only", "forbidden"),
    ("app with registration role but no server access", "app-registration-only", "http401"),
    ("user outside allowed domains, even with the role", "outsider-with-role", "http401"),
]


@pytest.fixture(scope="module")
def http():
    settings = secured_settings(registration_enabled=True, registration_catalog_site_url=CATALOG)
    with TestClient(
        create_app(settings, token_verifier=make_verifier(FACTORY)), base_url=PUBLIC_URL
    ) as client:
        yield McpHttp(client)


@pytest.mark.parametrize(("case", "token", "expected"), MATRIX, ids=[m[0] for m in MATRIX])
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("registration_find_guest", {"email": "learner@example.com"}),
        ("registration_onboard_learner", {"email": "new.learner@example.com"}),
        ("registration_revoke_site_access", {"email": "learner@example.com", "site_url": CATALOG}),
    ],
)
def test_registration_role_matrix(http, case, token, expected, tool, args):
    r = http.post("tools/call", {"name": tool, "arguments": args}, token=TOKENS[token])
    if expected == "http401":
        assert r.status_code == 401, case
        return
    assert r.status_code == 200, f"{case}: {r.text[:200]}"
    result = r.json()["result"]
    if expected == "ok":
        assert not result.get("isError"), f"{case}: {result}"
    else:
        assert result["isError"], case
        assert json.loads(result["content"][0]["text"])["error"]["code"] == "forbidden", case


def test_read_tools_do_not_need_the_registration_role(http):
    r = http.post(
        "tools/call", {"name": "sharepoint_list_sites", "arguments": {}}, token=TOKENS["staff-without-role"]
    )
    assert r.status_code == 200 and not r.json()["result"].get("isError")
