"""Error types for the Microsoft Graph layer.

Every failure surfaced to MCP clients is converted into a ``GraphError`` so tools can return
one standardised error payload: ``{"error": {"code", "message", "status", "request_id"}}``.
"""

from __future__ import annotations

from typing import Any


class GraphError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str = "graphError",
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.request_id = request_id

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "status": self.status,
                "request_id": self.request_id,
            }
        }

    def __repr__(self) -> str:
        return f"GraphError(status={self.status!r}, code={self.code!r}, message={self.message!r})"


class GraphAuthError(GraphError):
    """The server could not obtain an app-only token for Microsoft Graph."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=None, code="graphAuthFailed")


class NotFoundError(GraphError):
    def __init__(self, message: str, *, request_id: str | None = None) -> None:
        super().__init__(message, status=404, code="itemNotFound", request_id=request_id)


class InvalidInputError(GraphError):
    """Bad input caught before calling Graph (never reaches the network)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=400, code="invalidInput")


class ForbiddenError(GraphError):
    """Refused by the server's own rules (missing app role, list not deletable, ...)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=403, code="forbidden")


class ConflictError(GraphError):
    """A value in a unique column already exists (SharePoint answers HTTP 400; we report 409)."""

    def __init__(self, message: str = "", *, request_id: str | None = None) -> None:
        super().__init__(
            message or "A value in a unique column already exists in this list.",
            status=409,
            code="conflict",
            request_id=request_id,
        )


class PreconditionFailedError(GraphError):
    """The item changed since it was read: the etag sent as If-Match is stale."""

    def __init__(self, message: str = "", *, request_id: str | None = None) -> None:
        super().__init__(
            message or "The item changed since it was read (stale etag). Read it again and retry.",
            status=412,
            code="preconditionFailed",
            request_id=request_id,
        )
