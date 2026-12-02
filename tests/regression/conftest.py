from __future__ import annotations

import os

import pytest

from mcp_sharepoint.config import Settings
from mcp_sharepoint.server import create_mcp_server
from mcp_sharepoint.services import FakeSharePointService


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/regression" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.regression)


@pytest.fixture
def update_snapshots() -> bool:
    """Set MCPSP_UPDATE_SNAPSHOTS=1 (or use scripts/update-snapshots) to accept contract changes."""
    return os.environ.get("MCPSP_UPDATE_SNAPSHOTS") == "1"


CATALOG = "https://contoso.sharepoint.com/sites/CourseCatalog"
COURSE = "https://contoso.sharepoint.com/sites/Python101"


def fake_settings() -> Settings:
    """Every tool enabled (registration included), fake backends, no inbound auth."""
    return Settings(
        _env_file=None,
        registration_enabled=True,
        registration_catalog_site_url=CATALOG,
        registration_sites=[COURSE],
        allowed_email_domains=["contoso.com"],
    )


@pytest.fixture
def fake_mcp():
    return create_mcp_server(fake_settings(), FakeSharePointService())
