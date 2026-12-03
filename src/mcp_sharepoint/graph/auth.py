"""App-only (client credentials) token acquisition for Microsoft Graph using MSAL.

MSAL keeps an in-memory token cache and refreshes before expiry, so calling
``get_token`` on every request is cheap. MSAL is synchronous; we run it in a worker
thread so it never blocks the event loop.
"""

from __future__ import annotations

import logging
from typing import Protocol

import anyio
import msal

from .errors import GraphAuthError

logger = logging.getLogger(__name__)

GRAPH_DEFAULT_SCOPE = "https://graph.microsoft.com/.default"


class TokenProvider(Protocol):
    async def get_token(self) -> str: ...


class MsalTokenProvider:
    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str = "",
        certificate_pem: str = "",
        authority_host: str = "https://login.microsoftonline.com",
        scopes: list[str] | None = None,
        app: msal.ConfidentialClientApplication | None = None,
    ) -> None:
        self._scopes = scopes or [GRAPH_DEFAULT_SCOPE]
        self._client_id = client_id
        if bool(client_secret) == bool(certificate_pem):
            raise GraphAuthError("Configure exactly one app credential: a client secret or a certificate.")
        # A PEM bundle holding the private key and its certificate. MSAL derives the SHA-256
        # thumbprint from the certificate. Certificates are required for SharePoint REST app-only.
        self._credential: str | dict[str, str] = (
            {"private_key": certificate_pem, "public_certificate": certificate_pem}
            if certificate_pem
            else client_secret
        )
        self._authority = f"{authority_host.rstrip('/')}/{tenant_id}"
        # Created lazily: MSAL performs authority discovery over the network on construction,
        # and server startup must not depend on Entra ID being reachable.
        self._app = app

    def _acquire(self) -> dict:
        if self._app is None:
            try:
                self._app = msal.ConfidentialClientApplication(
                    client_id=self._client_id,
                    client_credential=self._credential,
                    authority=self._authority,
                )
            except ValueError as exc:  # bad tenant / authority unreachable / unreadable PEM
                raise GraphAuthError(f"Could not initialise MSAL for {self._authority}") from exc
        return self._app.acquire_token_for_client(self._scopes)

    async def get_token(self) -> str:
        result = await anyio.to_thread.run_sync(self._acquire)
        token = result.get("access_token") if isinstance(result, dict) else None
        if not token:
            # Never log the full result: it can echo request details. Error codes are safe.
            error = (result or {}).get("error", "unknown_error")
            description = (result or {}).get("error_description", "").split("\n")[0]
            logger.error("Graph token acquisition failed: %s", error)
            raise GraphAuthError(f"Could not acquire Microsoft Graph token ({error}): {description}")
        return token


class StaticTokenProvider:
    """Returns a fixed token. For tests and local experiments only."""

    def __init__(self, token: str = "test-token") -> None:  # noqa: S107 - test helper
        self._token = token

    async def get_token(self) -> str:
        return self._token
