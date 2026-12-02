import json

import pytest
from typer.testing import CliRunner

from mcp_sharepoint.cli import app
from mcp_sharepoint.onboarding import OnboardingSettings, build_worker
from mcp_sharepoint.onboarding.directory import GraphDirectory, SharePointSiteAccess
from mcp_sharepoint.onboarding.fakes import FakeCustomerSource
from mcp_sharepoint.onboarding.shopify import ShopifyClient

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
        sp = worker.site_access._clients[SITE]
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
