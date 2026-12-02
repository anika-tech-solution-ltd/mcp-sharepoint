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


@pytest.fixture
def fake_mcp():
    return create_mcp_server(Settings(_env_file=None), FakeSharePointService())
