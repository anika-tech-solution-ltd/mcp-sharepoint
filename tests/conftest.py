"""Shared fixtures.

Every test runs with a clean MCPSP_* / ONBOARD_* environment and without reading the developer's
.env file, so local configuration can never leak into (and silently change) test results.
"""

from __future__ import annotations

import os

import pytest

from mcp_sharepoint.config import Settings
from mcp_sharepoint.onboarding.config import OnboardingSettings

# Test-run switches, not server configuration.
_KEEP = {"MCPSP_UPDATE_SNAPSHOTS"}


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(("MCPSP_", "ONBOARD_")) and key not in _KEEP and not key.startswith("MCPSP_LIVE_"):
            monkeypatch.delenv(key, raising=False)
    # Tests that need a .env file pass _env_file explicitly.
    for cls in (Settings, OnboardingSettings):
        monkeypatch.setitem(cls.model_config, "env_file", None)
