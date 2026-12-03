import json

import pytest
from typer.testing import CliRunner

from mcp_sharepoint.cli import app
from mcp_sharepoint.onboarding import OnboardingSettings, build_worker
from mcp_sharepoint.onboarding.fakes import FakeCustomerSource
from mcp_sharepoint.onboarding.shopify import ShopifyClient
from mcp_sharepoint.registration.directory import GraphDirectory, SharePointSiteAccess

pytestmark = pytest.mark.unit

SITE = "https://anikatech.sharepoint.com/sites/CourseCatalog"
LIVE = dict(
    backend="live",
    shopify_shop="anikatech.myshopify.com",
    shopify_client_id="cid",
    shopify_client_secret="csecret",
    tenant_id="anikatech.onmicrosoft.com",
    client_id="app-id",
    client_certificate_pem="-----BEGIN PRIVATE KEY-----\n...",
    catalog_site_url=SITE,
)


async def test_fake_backend_uses_in_memory_components():
    async with build_worker(OnboardingSettings(_env_file=None)) as worker:
        assert isinstance(worker.source, FakeCustomerSource)


async def test_live_backend_wires_real_clients_without_network():
    # MSAL is created lazily, so building the worker makes no network calls.
    async with build_worker(OnboardingSettings(_env_file=None, **LIVE)) as worker:
        assert isinstance(worker.source, ShopifyClient)
        assert isinstance(worker.directory, GraphDirectory)
        assert isinstance(worker.site_access, SharePointSiteAccess)
        sp = worker.site_access._clients[SITE.lower()]
        assert sp.base_url == f"{SITE}/_api"
        assert sp._tokens._scopes == ["https://anikatech.sharepoint.com/.default"]


def test_cli_dry_run_with_fake_backend():
    result = CliRunner().invoke(app, ["onboard", "run", "--dry-run"])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output[result.output.index("{") :])
    assert summary["dry_run"] is True and summary["counts"]["would_onboard"] == 2


def test_cli_run_and_check_config(monkeypatch):
    assert CliRunner().invoke(app, ["onboard", "run"]).exit_code == 0
    result = CliRunner().invoke(app, ["onboard", "check-config"])
    assert result.exit_code == 0 and '"backend": "fake"' in result.output


def test_cli_rejects_bad_config(monkeypatch):
    monkeypatch.setenv("ONBOARD_ENVIRONMENT", "production")
    result = CliRunner().invoke(app, ["onboard", "run"])
    assert result.exit_code == 2


async def test_registration_service_live_wiring_shares_sharepoint_token_provider():
    from mcp_sharepoint.config import Settings
    from mcp_sharepoint.registration import build_registration_service

    settings = Settings(
        _env_file=None,
        backend="graph",
        tenant_id="t",
        graph_client_id="read",
        graph_client_secret="s",
        registration_enabled=True,
        registration_client_id="write",
        registration_client_certificate_pem="-----BEGIN PRIVATE KEY-----\n...",
        registration_catalog_site_url=SITE,
        registration_sites="https://anikatech.sharepoint.com/sites/Python101",
        allowed_email_domains="anikatechsolution.co.uk",
    )
    svc = build_registration_service(settings)
    clients = svc.site_access._clients
    assert len(clients) == 2
    a, b = clients.values()
    assert a._tokens is b._tokens and a._tokens._client_id == "write"
    assert svc.directory._graph._tokens._scopes == ["https://graph.microsoft.com/.default"]
    assert "anikatechsolution.co.uk" in svc.blocked_domains
    await svc.aclose()


def test_check_registration_cli(monkeypatch):
    assert CliRunner().invoke(app, ["check-registration"]).exit_code == 2  # not enabled
    monkeypatch.setenv("MCPSP_REGISTRATION_ENABLED", "true")
    monkeypatch.setenv("MCPSP_REGISTRATION_CATALOG_SITE_URL", SITE)
    result = CliRunner().invoke(app, ["check-registration", "--email", "learner@example.com"])
    assert result.exit_code == 0, result.output
    assert "PASS  Graph" in result.output and "PASS  SharePoint" in result.output
    assert "would accept learner@example.com" in result.output


def test_check_registration_cli_staff_email_is_info_not_failure(monkeypatch):
    monkeypatch.setenv("MCPSP_REGISTRATION_ENABLED", "true")
    monkeypatch.setenv("MCPSP_REGISTRATION_CATALOG_SITE_URL", SITE)
    monkeypatch.setenv("MCPSP_ALLOWED_EMAIL_DOMAINS", "contoso.com")
    for email, reason in [
        ("admin@contoso.com", "staff accounts"),  # blocked domain
        ("sam@partner.example", "member (staff) account"),  # member with an external mail
    ]:
        result = CliRunner().invoke(app, ["check-registration", "--email", email])
        assert result.exit_code == 0, result.output
        assert "PASS  Graph" in result.output and "FAIL" not in result.output
        assert f"would refuse {email}" in result.output and reason in result.output
