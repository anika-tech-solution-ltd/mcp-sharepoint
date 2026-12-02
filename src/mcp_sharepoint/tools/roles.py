"""App-role checks for write tools.

Write tools need an app role in the caller's Entra token (``roles`` claim), on top of the normal
server access checks. Locally, without inbound auth, there is no token and no check.
"""

from collections.abc import Awaitable, Callable
from typing import TypeVar

from mcp.server.auth.middleware.auth_context import get_access_token
from pydantic import BaseModel

from ..graph import GraphError

M = TypeVar("M", bound=BaseModel)


class ForbiddenError(GraphError):
    def __init__(self, role: str, what: str) -> None:
        super().__init__(
            f"The caller needs the '{role}' app role to use {what}.", status=403, code="forbidden"
        )


def caller_roles() -> list[str] | None:
    """Roles in the caller's token; ``None`` when the server runs without inbound auth (local dev)."""
    token = get_access_token()
    if token is None:
        return None
    return list((token.claims or {}).get("roles") or [])


def role_guard(
    role: str, *, required: bool, what: str
) -> Callable[[Callable[[], Awaitable[M]]], Callable[[], Awaitable[M]]]:
    """Wrap a tool call so it raises ForbiddenError unless the caller carries ``role``."""

    def guarded(call: Callable[[], Awaitable[M]]) -> Callable[[], Awaitable[M]]:
        async def run() -> M:
            roles = caller_roles()
            if required and (roles is None or role not in roles):
                raise ForbiddenError(role, what)
            return await call()

        return run

    return guarded
