"""ASGI middleware enforcing the Origin / Host allowlists and answering CORS preflights.

Requests from non-browser clients (Claude, agents, scripts) carry no ``Origin`` header and
pass through to bearer-token authentication, where the email-domain allowlist applies.
Browser requests must come from an allowed origin - this is also the MCP spec's required
defence against DNS-rebinding attacks.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .allowlist import host_allowed, origin_allowed

logger = logging.getLogger("mcp_sharepoint.security")

ALLOW_HEADERS = "Authorization, Content-Type, Mcp-Session-Id, Mcp-Protocol-Version, Last-Event-ID"
EXPOSE_HEADERS = "Mcp-Session-Id, WWW-Authenticate"


class AllowlistMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_origins: Iterable[str],
        allowed_hosts: Iterable[str] = (),
        exempt_paths: Iterable[str] = ("/health", "/healthz"),
    ) -> None:
        self.app = app
        self.allowed_origins = list(allowed_origins)
        self.allowed_hosts = list(allowed_hosts)
        self.exempt_paths = set(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in self.exempt_paths:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if self.allowed_hosts and not host_allowed(host, self.allowed_hosts):
            logger.warning("Rejected request: host not allowed", extra={"host": host[:200]})
            await _deny(send, 403, "host_not_allowed", "Host is not allowed")
            return

        origin = headers.get("origin")
        if origin is None:
            await self.app(scope, receive, send)
            return

        if not origin_allowed(origin, self.allowed_origins):
            logger.warning("Rejected request: origin not allowed", extra={"origin": origin[:200]})
            await _deny(send, 403, "origin_not_allowed", "Origin is not allowed")
            return

        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        *_cors_headers(origin),
                        (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
                        (b"access-control-allow-headers", ALLOW_HEADERS.encode()),
                        (b"access-control-max-age", b"600"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *_cors_headers(origin)]
            await send(message)

        await self.app(scope, receive, send_with_cors)


def _cors_headers(origin: str) -> list[tuple[bytes, bytes]]:
    return [
        (b"access-control-allow-origin", origin.encode("latin-1")),
        (b"access-control-expose-headers", EXPOSE_HEADERS.encode()),
        (b"vary", b"Origin"),
    ]


async def _deny(send: Send, status: int, code: str, message: str) -> None:
    body = json.dumps({"error": {"code": code, "message": message}}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})
