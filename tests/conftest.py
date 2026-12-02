"""Shared fixtures.

Every test runs with a clean MCPSP_* / ONBOARD_* environment so a developer's local .env or shell
variables can never leak into (and silently change) test results.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(("MCPSP_", "ONBOARD_")) and not key.startswith("MCPSP_LIVE_"):
            monkeypatch.delenv(key, raising=False)
