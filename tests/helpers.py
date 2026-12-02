"""Test helpers shared across suites (importable as ``tests.helpers``)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures"
GRAPH = "https://graph.microsoft.com/v1.0"

HR_SITE_ID = (
    "contoso.sharepoint.com,22222222-2222-2222-2222-222222222222,bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
)


def graph_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / "graph" / f"{name}.json").read_text(encoding="utf-8"))
