"""Thin async Microsoft Graph client: auth header, retries, throttling and error mapping."""

from __future__ import annotations

import logging
import random
from typing import Any

import anyio
import httpx

from .auth import TokenProvider
from .errors import (
    ConflictError,
    GraphError,
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 30.0


class GraphClient:
    def __init__(
        self,
        token_provider: TokenProvider,
        *,
        base_url: str = "https://graph.microsoft.com/v1.0",
        timeout: float = 30.0,
        max_retries: int = 3,
        http_client: httpx.AsyncClient | None = None,
        backoff_base: float = 0.5,
    ) -> None:
        self._tokens = token_provider
        self.base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def is_graph_url(self, url: str) -> bool:
        """True if ``url`` points at our configured Graph endpoint.

        Used to validate pagination tokens (``@odata.nextLink``) handed back by clients: we must
        never attach our Graph bearer token to an arbitrary, client-supplied URL.
        """
        try:
            candidate = httpx.URL(url)
        except (httpx.InvalidURL, TypeError):
            return False
        base = httpx.URL(self.base_url)
        return (
            candidate.scheme == base.scheme
            and candidate.host == base.host
            and candidate.port == base.port
            and not candidate.userinfo
            and candidate.path.startswith(base.path.rstrip("/") + "/")
            and ".." not in candidate.path.split("/")
        )

    async def get(
        self,
        path_or_url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if path_or_url.startswith(("http://", "https://")):
            if not self.is_graph_url(path_or_url):
                raise InvalidInputError("Refusing to call a URL outside the Microsoft Graph endpoint.")
            url = path_or_url
        else:
            url = f"{self.base_url}/{path_or_url.lstrip('/')}"
        return await self._request("GET", url, params=params, headers=headers)

    async def post(
        self,
        path: str,
        *,
        json: dict[str, Any] | None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        """POST to a path relative to ``base_url`` (absolute URLs are not accepted for writes).

        ``idempotent=False`` (e.g. creating a list item) retries only when the request certainly
        was not processed (429, or a failure to connect), so a retry can never create a duplicate.
        """
        return await self._request(
            "POST", self._write_url(path), params=params, headers=headers, json=json, idempotent=idempotent
        )

    async def patch(
        self,
        path: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str] | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        """``idempotent=False`` for a conditional (If-Match) update: after a lost response a retry
        would fail with 412 although the first attempt succeeded."""
        return await self._request(
            "PATCH", self._write_url(path), params=None, headers=headers, json=json, idempotent=idempotent
        )

    async def delete(self, path: str, *, headers: dict[str, str] | None = None) -> dict[str, Any]:
        return await self._request("DELETE", self._write_url(path), params=None, headers=headers)

    def _write_url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            raise InvalidInputError("Writes only accept paths relative to the configured endpoint.")
        return f"{self.base_url}/{path.lstrip('/')}"

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        json: dict[str, Any] | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        attempt = 0
        retryable_status = RETRYABLE_STATUS if idempotent else frozenset({429})
        while True:
            token = await self._tokens.get_token()
            request_headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if headers:
                request_headers.update(headers)
            try:
                response = await self._http.request(
                    method, url, params=params, headers=request_headers, json=json
                )
            except httpx.TransportError as exc:
                safe = idempotent or isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout)
                if safe and attempt < self._max_retries:
                    attempt += 1
                    await anyio.sleep(self._backoff(attempt))
                    continue
                raise GraphError(f"Network error calling Microsoft Graph: {exc.__class__.__name__}") from exc

            if response.status_code in retryable_status and attempt < self._max_retries:
                attempt += 1
                delay = self._retry_after(response) or self._backoff(attempt)
                logger.warning(
                    "Graph %s returned %s; retry %d/%d in %.1fs",
                    method,
                    response.status_code,
                    attempt,
                    self._max_retries,
                    delay,
                )
                await anyio.sleep(delay)
                continue

            if response.is_success:
                if not response.content:
                    return {}
                return response.json()

            raise self._to_error(response)

    def _backoff(self, attempt: int) -> float:
        return self._backoff_base * (2 ** (attempt - 1)) + random.uniform(0, self._backoff_base)  # noqa: S311

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if value is None:
            return None
        try:
            return min(float(value), MAX_RETRY_AFTER_SECONDS)
        except ValueError:
            return None

    @staticmethod
    def _to_error(response: httpx.Response) -> GraphError:
        request_id = response.headers.get("request-id") or response.headers.get("client-request-id")
        code, message = "graphError", f"Microsoft Graph returned HTTP {response.status_code}"
        try:
            body = response.json()
            err = (body.get("error") or body.get("odata.error") or {}) if isinstance(body, dict) else {}
            code = err.get("code") or code
            raw_message = err.get("message")
            if isinstance(raw_message, dict):  # SharePoint REST: {"lang": ..., "value": ...}
                raw_message = raw_message.get("value")
            message = raw_message or message
        except ValueError:
            pass
        status = response.status_code
        if status == 404:
            return NotFoundError(message, request_id=request_id)
        if status == 412:
            return PreconditionFailedError(request_id=request_id)
        # SharePoint reports a duplicate in a unique column as HTTP 400 invalidRequest, "One or more
        # fields with unique constraints already has the provided value." (verified 2026-12-02).
        if status == 409 or (status == 400 and "unique constraint" in str(message).lower()):
            return ConflictError(request_id=request_id)
        if status == 429:
            return GraphError(
                "Microsoft Graph is throttling requests; retry later.",
                status=429,
                code="throttled",
                request_id=request_id,
            )
        return GraphError(message, status=response.status_code, code=code, request_id=request_id)
