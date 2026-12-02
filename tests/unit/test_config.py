import re

import pytest

from mcp_sharepoint.config import AuthMode, Backend, Environment, Settings

pytestmark = pytest.mark.unit


def make(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_defaults_are_local_fake_no_auth():
    s = make()
    assert s.environment is Environment.LOCAL
    assert s.backend is Backend.FAKE
    assert s.auth_mode is AuthMode.NONE
    assert not s.is_production


def test_csv_lists_are_split_trimmed_and_normalised(monkeypatch):
    monkeypatch.setenv("MCPSP_ALLOWED_EMAIL_DOMAINS", " Contoso.com , @fabrikam.co.uk,, ")
    monkeypatch.setenv("MCPSP_ALLOWED_ORIGINS", "https://Claude.ai/ ,https://*.contoso.com")
    monkeypatch.setenv("MCPSP_ALLOWED_HOSTS", "MCP.Contoso.com")
    s = Settings(_env_file=None)
    assert s.allowed_email_domains == ["contoso.com", "fabrikam.co.uk"]
    assert s.allowed_origins == ["https://claude.ai", "https://*.contoso.com"]
    assert s.allowed_hosts == ["mcp.contoso.com"]


def test_graph_backend_requires_credentials():
    with pytest.raises(ValueError) as exc:
        make(backend="graph")
    msg = str(exc.value)
    assert "MCPSP_TENANT_ID" in msg
    assert "MCPSP_GRAPH_CLIENT_ID" in msg
    assert "MCPSP_GRAPH_CLIENT_SECRET" in msg


def test_entra_auth_requires_audience_and_tenant():
    with pytest.raises(ValueError) as exc:
        make(auth_mode="entra")
    assert "MCPSP_AUTH_AUDIENCE" in str(exc.value)
    assert "MCPSP_ALLOWED_TENANT_IDS" in str(exc.value)


def test_allowed_tenants_default_to_own_tenant():
    s = make(auth_mode="entra", auth_audience="api://x", tenant_id="ABC")
    assert s.effective_allowed_tenant_ids == ["abc"]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"backend": "fake"}, "MCPSP_BACKEND=graph"),
        ({"auth_mode": "none"}, "MCPSP_AUTH_MODE=entra"),
        ({"allowed_email_domains": []}, "MCPSP_ALLOWED_EMAIL_DOMAINS"),
        ({"allowed_origins": ["*"]}, "bare '*'"),
    ],
)
def test_production_rejects_unsafe_settings(overrides, expected):
    base = dict(
        environment="production",
        backend="graph",
        tenant_id="t",
        graph_client_id="c",
        graph_client_secret="s",
        auth_mode="entra",
        auth_audience="api://c",
        allowed_email_domains=["contoso.com"],
    )
    base.update(overrides)
    with pytest.raises(ValueError, match=re.escape(expected)):
        make(**base)


def test_valid_production_config():
    s = make(
        environment="production",
        backend="graph",
        tenant_id="t",
        graph_client_id="c",
        graph_client_secret="s",
        auth_mode="entra",
        auth_audience="api://c",
        allowed_email_domains=["contoso.com"],
    )
    assert s.is_production


def test_public_summary_never_contains_secret():
    s = make(graph_client_secret="super-secret-value")
    assert "super-secret-value" not in str(s.public_summary())
    assert "super-secret-value" not in repr(s)


REG = dict(
    registration_enabled=True,
    registration_catalog_site_url="https://anikatech.sharepoint.com/sites/CourseCatalog/",
    registration_sites="https://anikatech.sharepoint.com/sites/Python101, https://anikatech.sharepoint.com/sites/coursecatalog",
)


def test_registration_sites_are_normalised_and_deduplicated():
    s = Settings(_env_file=None, **REG)
    assert s.registration_managed_sites == [
        "https://anikatech.sharepoint.com/sites/CourseCatalog",
        "https://anikatech.sharepoint.com/sites/Python101",
    ]
    assert s.registration_redirect_url == "https://anikatech.sharepoint.com/sites/CourseCatalog"
    assert s.public_summary()["registration_enabled"] is True


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"registration_catalog_site_url": ""}, "CATALOG_SITE_URL is required"),
        ({"registration_sites": "https://evil.example/sites/x"}, "registration site must be"),
        ({"registration_invite_redirect_url": "http://x"}, "must be https"),
        ({"registration_role": ""}, "must not be empty"),
        (
            {"backend": "graph", "tenant_id": "t", "graph_client_id": "read", "graph_client_secret": "s"},
            "REGISTRATION_CLIENT_ID",
        ),
        (
            {
                "backend": "graph",
                "tenant_id": "t",
                "graph_client_id": "same",
                "graph_client_secret": "s",
                "registration_client_id": "same",
                "registration_client_certificate_pem": "-----BEGIN x",
            },
            "must not be the read app",
        ),
    ],
)
def test_registration_misconfiguration_is_rejected(override, message):
    with pytest.raises(ValueError, match=message):
        Settings(_env_file=None, **{**REG, **override})


def test_registration_disabled_needs_nothing():
    assert Settings(_env_file=None).registration_enabled is False


def test_registration_certificate_can_come_from_a_file(tmp_path):
    pem = tmp_path / "cert.pem"
    pem.write_text("-----BEGIN PRIVATE KEY-----\nabc\n", encoding="utf-8")
    s = Settings(_env_file=None, registration_client_certificate_file=str(pem))
    assert s.registration_client_certificate_pem.get_secret_value().startswith("-----BEGIN")
    with pytest.raises(ValueError, match="cannot be read"):
        Settings(_env_file=None, registration_client_certificate_file=str(tmp_path / "missing.pem"))
