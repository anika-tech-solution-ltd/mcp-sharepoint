from __future__ import annotations

import itertools
from typing import Any

import pytest
from starlette.testclient import TestClient

from mcp_sharepoint.config import Settings
from mcp_sharepoint.server import create_app
from tests.helpers import ALLOWED_DOMAIN, AUDIENCE, AUTOMATION_APP_ID, TENANT_ID, TokenFactory, make_verifier

PROTOCOL_VERSION = "2025-06-18"
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Mcp-Protocol-Version": PROTOCOL_VERSION,
}
PUBLIC_URL = "https://mcp.anikatechsolution.co.uk"


class McpHttp:
    """Minimal JSON-RPC-over-HTTP helper around a Starlette TestClient."""

    def __init__(self, client: TestClient, token: str | None = None) -> None:
        self.client = client
        self.token = token
        self._ids = itertools.count(1)

    def post(self, method: str, params: dict[str, Any] | None = None, *, headers=None, token=...):
        h = dict(MCP_HEADERS)
        tok = self.token if token is ... else token
        if tok:
            h["Authorization"] = f"Bearer {tok}"
        h.update(headers or {})
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": next(self._ids), "method": method}
        if params is not None:
            body["params"] = params
        return self.client.post("/mcp", json=body, headers=h)

    def initialize(self, **kw):
        return self.post(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1"},
            },
            **kw,
        )

    def call(self, tool: str, arguments: dict[str, Any], **kw) -> dict[str, Any]:
        r = self.post("tools/call", {"name": tool, "arguments": arguments}, **kw)
        assert r.status_code == 200, r.text
        return r.json()["result"]


@pytest.fixture(scope="session")
def token_factory() -> TokenFactory:
    return TokenFactory()


def secured_settings(**overrides) -> Settings:
    values: dict[str, Any] = dict(
        environment="test",
        backend="fake",
        auth_mode="entra",
        auth_audience=AUDIENCE,
        tenant_id=TENANT_ID,
        allowed_email_domains=[ALLOWED_DOMAIN],
        allowed_client_app_ids=[AUTOMATION_APP_ID],
        allowed_origins=["https://claude.ai", "https://*.anikatechsolution.co.uk"],
        allowed_hosts=["mcp.anikatechsolution.co.uk", "testserver"],
        public_base_url=PUBLIC_URL,
        enable_console=True,
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def open_http():
    """App with no inbound auth (local-dev shape), fake backend."""
    app = create_app(Settings(_env_file=None, enable_console=True))
    with TestClient(app) as client:
        yield McpHttp(client)


@pytest.fixture
def secured_http(token_factory):
    """App shaped like production: Entra auth + domain allowlists, fake backend."""
    settings = secured_settings()
    app = create_app(settings, token_verifier=make_verifier(token_factory))
    with TestClient(app, base_url=PUBLIC_URL) as client:
        yield McpHttp(client, token=token_factory.user_token())
