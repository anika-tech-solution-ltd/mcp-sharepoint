"""Security regression matrix for the domain restrictions.

Each row is one request shape against a production-shaped app (Entra auth, email-domain,
origin and host allowlists). Any change to access control must keep every row green;
add a row whenever a new rule or bypass is considered.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from mcp_sharepoint.server import create_app
from tests.helpers import ALLOWED_DOMAIN, OTHER_TENANT_ID, TokenFactory, make_verifier
from tests.integration.conftest import PUBLIC_URL, McpHttp, secured_settings

FACTORY = TokenFactory()

GOOD_USER = FACTORY.user_token()
GOOD_APP = FACTORY.app_token()
TOKENS = {
    "none": None,
    "good-user": GOOD_USER,
    "good-app": GOOD_APP,
    "user-gmail": FACTORY.user_token(preferred_username="eve@gmail.com"),
    "user-lookalike-domain": FACTORY.user_token(preferred_username=f"eve@{ALLOWED_DOMAIN}.evil.com"),
    "user-guest-upn": FACTORY.user_token(preferred_username=f"eve_gmail.com#EXT#@{ALLOWED_DOMAIN}"),
    "user-other-tenant": FACTORY.user_token(
        tid=OTHER_TENANT_ID, iss=f"https://login.microsoftonline.com/{OTHER_TENANT_ID}/v2.0"
    ),
    "user-wrong-audience": FACTORY.user_token(aud="api://not-us"),
    "user-no-scope": FACTORY.user_token(scp="User.Read"),
    "user-expired": FACTORY.user_token(exp=1_000_000_000, iat=999_999_000, nbf=999_999_000),
    "app-not-allowlisted": FACTORY.app_token(azp="55555555-aaaa-bbbb-cccc-000000000005"),
    "app-no-role": FACTORY.app_token(roles=["Other.Role"]),
    "garbage": "not.a.jwt",
}

# (case id, token key, extra headers, expected HTTP status)
MATRIX = [
    ("server-to-server user from allowed domain", "good-user", {}, 200),
    ("server-to-server automation app", "good-app", {}, 200),
    ("no token", "none", {}, 401),
    ("user from gmail.com", "user-gmail", {}, 401),
    ("look-alike domain", "user-lookalike-domain", {}, 401),
    ("guest UPN with allowed host domain", "user-guest-upn", {}, 401),
    ("other tenant", "user-other-tenant", {}, 401),
    ("token for another API", "user-wrong-audience", {}, 401),
    ("token without API scope", "user-no-scope", {}, 401),
    ("expired token", "user-expired", {}, 401),
    ("app not on allowlist", "app-not-allowlisted", {}, 401),
    ("app without MCP.Access role", "app-no-role", {}, 401),
    ("garbage token", "garbage", {}, 401),
    ("browser on claude.ai", "good-user", {"Origin": "https://claude.ai"}, 200),
    ("browser on company subdomain", "good-user", {"Origin": "https://portal.anikatechsolution.co.uk"}, 200),
    ("browser on own console origin", "good-user", {"Origin": PUBLIC_URL}, 200),
    ("browser on foreign site, valid token", "good-user", {"Origin": "https://evil.example.com"}, 403),
    (
        "browser on look-alike origin",
        "good-user",
        {"Origin": "https://anikatechsolution.co.uk.evil.com"},
        403,
    ),
    ("browser on http (downgrade)", "good-user", {"Origin": "http://portal.anikatechsolution.co.uk"}, 403),
    ("null origin (sandboxed iframe)", "good-user", {"Origin": "null"}, 403),
    ("DNS rebinding host", "good-user", {"Host": "rebind.evil.com"}, 403),
]


@pytest.fixture(scope="module")
def http():
    app = create_app(secured_settings(), token_verifier=make_verifier(FACTORY))
    with TestClient(app, base_url=PUBLIC_URL) as client:
        yield McpHttp(client)


@pytest.mark.parametrize(("case", "token", "headers", "expected"), MATRIX, ids=[m[0] for m in MATRIX])
def test_access_matrix(http, case, token, headers, expected):
    r = http.initialize(token=TOKENS[token], headers=headers)
    assert r.status_code == expected, f"{case}: {r.status_code} {r.text[:200]}"


def test_tool_call_also_enforced_not_just_initialize(http):
    r = http.post(
        "tools/call", {"name": "sharepoint_list_sites", "arguments": {}}, token=TOKENS["user-gmail"]
    )
    assert r.status_code == 401
    ok = http.post("tools/call", {"name": "sharepoint_list_sites", "arguments": {}}, token=GOOD_USER)
    assert ok.status_code == 200 and not ok.json()["result"].get("isError")
