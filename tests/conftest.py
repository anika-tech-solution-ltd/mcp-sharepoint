"""Shared fixtures.

Every test runs with a clean MCPSP_* / ONBOARD_* environment so a developer's local .env or shell
variables can never leak into (and silently change) test results.
"""

from __future__ import annotations

import os

import pytest

# Test-run switches, not server configuration.
_KEEP = {"MCPSP_UPDATE_SNAPSHOTS"}


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(("MCPSP_", "ONBOARD_")) and key not in _KEEP and not key.startswith("MCPSP_LIVE_"):
            monkeypatch.delenv(key, raising=False)
