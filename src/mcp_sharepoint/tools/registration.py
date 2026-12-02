"""Guest registration tools (write). Registered only when MCPSP_REGISTRATION_ENABLED=true.

Every call requires the caller's token to carry the app role MCPSP_REGISTRATION_ROLE
(default ``Registration.Manage``), on top of the normal server access checks. Assign that role
to staff users or to an automation app in the MCP server's Entra app.

Adding a tool? Follow docs/ADDING_A_TOOL.md.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated, TypeVar

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from ..audit import run_tool
from ..graph import GraphError
from ..registration.models import GuestStatus, InviteResult, OnboardResult, SiteAccessChange
from ..registration.service import RegistrationService

M = TypeVar("M", bound=BaseModel)

LOOKUP = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
ADDITIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
REMOVAL = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)

Email = Annotated[
    str,
    Field(description="The learner's email address, e.g. 'asha@example.com'.", min_length=3, max_length=254),
]
DisplayName = Annotated[
    str | None,
    Field(description="Name shown in the directory and the invitation, e.g. 'Asha Patel'.", max_length=256),
]


class ForbiddenError(GraphError):
    def __init__(self, role: str) -> None:
        super().__init__(
            f"The caller needs the '{role}' app role to use registration tools.", status=403, code="forbidden"
        )


def caller_roles() -> list[str] | None:
    """Roles in the caller's token; ``None`` when the server runs without inbound auth (local dev)."""
    token = get_access_token()
    if token is None:
        return None
    return list((token.claims or {}).get("roles") or [])


def register_registration_tools(
    mcp: MCPServer, service: RegistrationService, *, role: str, require_role: bool
) -> None:
    sites = ", ".join(service.managed_sites)

    def guarded(call: Callable[[], Awaitable[M]]) -> Callable[[], Awaitable[M]]:
        async def run() -> M:
            roles = caller_roles()
            if require_role and (roles is None or role not in roles):
                raise ForbiddenError(role)
            return await call()

        return run

    @mcp.tool(
        name="registration_find_guest",
        title="Find guest",
        description=(
            "Look up a learner by email: whether a guest account exists, whether the invitation "
            f"has been accepted, and their access to each managed site ({sites})."
        ),
        annotations=LOOKUP,
    )
    async def registration_find_guest(email: Email) -> Annotated[CallToolResult, GuestStatus]:
        return await run_tool(
            "registration_find_guest", {"email": email}, guarded(lambda: service.status(email))
        )

    @mcp.tool(
        name="registration_invite_guest",
        title="Invite guest",
        description=(
            "Create an external guest account for a learner and email them an invitation. "
            "If a guest with this email already exists it is returned unchanged (invited=false). "
            "Does not grant site access; use registration_onboard_learner for invite + catalog access."
        ),
        annotations=ADDITIVE,
    )
    async def registration_invite_guest(
        email: Email, display_name: DisplayName = None
    ) -> Annotated[CallToolResult, InviteResult]:
        args = {"email": email, "display_name": display_name}
        return await run_tool(
            "registration_invite_guest", args, guarded(lambda: service.invite(email, display_name))
        )

    @mcp.tool(
        name="registration_onboard_learner",
        title="Onboard learner",
        description=(
            "Initial registration: invite the learner as a guest (if not already) and give them read "
            f"access to the course catalog site ({service.catalog_site}). Safe to repeat."
        ),
        annotations=ADDITIVE,
    )
    async def registration_onboard_learner(
        email: Email, display_name: DisplayName = None
    ) -> Annotated[CallToolResult, OnboardResult]:
        args = {"email": email, "display_name": display_name}
        return await run_tool(
            "registration_onboard_learner", args, guarded(lambda: service.onboard(email, display_name))
        )

    @mcp.tool(
        name="registration_grant_site_access",
        title="Grant site access",
        description=(
            "Give an existing guest read access to a managed site (adds them to its Visitors group). "
            f"Managed sites: {sites}. Defaults to the catalog site. The guest must be invited first."
        ),
        annotations=ADDITIVE,
    )
    async def registration_grant_site_access(
        email: Email,
        site_url: Annotated[
            str | None, Field(description="A managed site URL. Omit for the catalog site.", max_length=1000)
        ] = None,
    ) -> Annotated[CallToolResult, SiteAccessChange]:
        args = {"email": email, "site_url": site_url}
        return await run_tool(
            "registration_grant_site_access", args, guarded(lambda: service.grant(email, site_url))
        )

    @mcp.tool(
        name="registration_revoke_site_access",
        title="Revoke site access",
        description=(
            "Remove a guest's read access to a managed site (removes them from its Visitors group). "
            "The guest account itself is kept."
        ),
        annotations=REMOVAL,
    )
    async def registration_revoke_site_access(
        email: Email,
        site_url: Annotated[
            str, Field(description=f"A managed site URL: {sites}.", min_length=1, max_length=1000)
        ],
    ) -> Annotated[CallToolResult, SiteAccessChange]:
        args = {"email": email, "site_url": site_url}
        return await run_tool(
            "registration_revoke_site_access", args, guarded(lambda: service.revoke(email, site_url))
        )
