"""Who may call the list write tools, on a production-shaped app.

Server access rules still apply (allowed domain / allowlisted app); on top of that the token must
carry the list write app role. The registration role does NOT grant list writes, and vice versa.
"""

from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from mcp_sharepoint.server import create_app
from tests.helpers import TokenFactory, make_verifier
from tests.integration.conftest import PUBLIC_URL, McpHttp, secured_settings
from tests.regression.conftest import CATALOG, DATA_SITE

FACTORY = TokenFactory()
ROLE = "Lists.Write"

TOKENS = {
    "staff-with-role": FACTORY.user_token(roles=[ROLE]),
    "staff-without-role": FACTORY.user_token(),
    "staff-registration-role-only": FACTORY.user_token(roles=["Registration.Manage"]),
    "staff-role-wrong-case": FACTORY.user_token(roles=["lists.write"]),
    "app-with-role": FACTORY.app_token(roles=["MCP.Access", ROLE]),
    "app-access-only": FACTORY.app_token(roles=["MCP.Access"]),
    "app-list-role-only": FACTORY.app_token(roles=[ROLE]),  # lacks MCP.Access: rejected at the door
    "outsider-with-role": FACTORY.user_token(preferred_username="eve@gmail.com", roles=[ROLE]),
}

MATRIX = [
    ("staff user assigned the role", "staff-with-role", "ok"),
    ("staff user without the role", "staff-without-role", "forbidden"),
    ("registration role does not allow list writes", "staff-registration-role-only", "forbidden"),
    ("role names are exact (case-sensitive)", "staff-role-wrong-case", "forbidden"),
    ("automation app with both roles", "app-with-role", "ok"),
    ("automation app with server access only", "app-access-only", "forbidden"),
    ("app with list role but no server access", "app-list-role-only", "http401"),
    ("user outside allowed domains, even with the role", "outsider-with-role", "http401"),
]


@pytest.fixture(scope="module")
def http():
    settings = secured_settings(
        registration_enabled=True,
        registration_catalog_site_url=CATALOG,
        list_write_enabled=True,
        list_write_sites=[DATA_SITE],
        list_write_deletable_lists=["Registrations"],
    )
    with TestClient(
        create_app(settings, token_verifier=make_verifier(FACTORY)), base_url=PUBLIC_URL
    ) as client:
        yield McpHttp(client)


@pytest.mark.parametrize(("case", "token", "expected"), MATRIX, ids=[m[0] for m in MATRIX])
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("sharepoint_create_item", {"list": "Registrations", "fields": {"Title": "x"}}),
        ("sharepoint_delete_item", {"list": "Registrations", "item_id": "999"}),
    ],
)
def test_list_write_role_matrix(http, case, token, expected, tool, args):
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


def test_list_writer_cannot_use_registration_tools(http):
    r = http.post(
        "tools/call",
        {"name": "registration_find_guest", "arguments": {"email": "learner@example.com"}},
        token=TOKENS["staff-with-role"],
    )
    assert json.loads(r.json()["result"]["content"][0]["text"])["error"]["code"] == "forbidden"


def test_audit_log_records_column_names_not_values(http, caplog):
    caplog.set_level("INFO", logger="mcp_sharepoint.audit")
    http.post(
        "tools/call",
        {
            "name": "sharepoint_create_item",
            "arguments": {"list": "Registrations", "fields": {"Title": "x", "Email": "secret@example.com"}},
        },
        token=TOKENS["staff-with-role"],
    )
    records = [r for r in caplog.records if "sharepoint_create_item" in r.getMessage()]
    assert records
    logged = json.dumps([getattr(r, "args_", None) or r.__dict__ for r in records], default=str)
    assert "secret@example.com" not in logged and "Email" in logged
