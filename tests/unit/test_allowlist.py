import pytest

from mcp_sharepoint.security import email_domain_allowed, host_allowed, origin_allowed

pytestmark = pytest.mark.unit

ORIGINS = [
    "https://claude.ai",
    "https://*.anikatechsolution.co.uk",
    "http://localhost:*",
    "http://127.0.0.1:8080",
]


@pytest.mark.parametrize(
    "origin",
    [
        "https://claude.ai",
        "https://CLAUDE.ai",
        "https://claude.ai:443",
        "https://portal.anikatechsolution.co.uk",
        "https://a.b.anikatechsolution.co.uk",
        "http://localhost:6274",
        "http://localhost",
        "http://127.0.0.1:8080",
    ],
)
def test_origin_allowed(origin):
    assert origin_allowed(origin, ORIGINS)


@pytest.mark.parametrize(
    "origin",
    [
        "http://claude.ai",  # wrong scheme
        "https://claude.ai:8443",  # wrong port
        "https://evilclaude.ai",
        "https://claude.ai.evil.com",
        "https://anikatechsolution.co.uk",  # apex is not covered by *.
        "https://evilanikatechsolution.co.uk",
        "https://anikatechsolution.co.uk.evil.com",
        "http://127.0.0.1:9999",
        "null",
        "",
        "file://",
        "https://user@claude.ai",
        "https://claude.ai/path",
        "javascript:alert(1)",
    ],
)
def test_origin_rejected(origin):
    assert not origin_allowed(origin, ORIGINS)


def test_origin_with_empty_allowlist_rejects_everything():
    assert not origin_allowed("https://claude.ai", [])


@pytest.mark.parametrize(
    ("host", "patterns", "expected"),
    [
        ("mcp.anikatechsolution.co.uk", ["mcp.anikatechsolution.co.uk"], True),
        ("MCP.anikatechsolution.co.uk:443", ["mcp.anikatechsolution.co.uk"], True),
        ("mcp-sharepoint-abc-nw.a.run.app", ["*.run.app"], True),
        ("localhost:8080", ["localhost:*"], True),
        ("localhost:8080", ["localhost:8080"], True),
        ("localhost:8081", ["localhost:8080"], False),
        ("localhost:8080", ["localhost"], False),
        ("evil.com", ["mcp.anikatechsolution.co.uk"], False),
        ("run.app", ["*.run.app"], False),
        ("", ["*"], False),
        ("[::1]:8080", ["[::1]:*"], True),
    ],
)
def test_host_allowed(host, patterns, expected):
    assert host_allowed(host, patterns) is expected


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        ("arvind@anikatechsolution.co.uk", True),
        ("Arvind@AnikaTechSolution.co.uk", True),
        ("someone@sub.partner.com", True),
        ("someone@partner.com", False),  # only *.partner.com configured
        ("someone@gmail.com", False),
        ("arvind@anikatechsolution.co.uk.evil.com", False),
        ("arvind@evil-anikatechsolution.co.uk", False),
        ("user_gmail.com#EXT#@anikatechsolution.co.uk", False),  # guest UPN masquerading
        ("no-at-sign", False),
        ("", False),
        (None, False),
    ],
)
def test_email_domain_allowed(identity, expected):
    assert email_domain_allowed(identity, ["anikatechsolution.co.uk", "*.partner.com"]) is expected
