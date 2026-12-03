"""Assembly of the MCP server and the ASGI application served by uvicorn / Cloud Run.

Request path (outermost first):
    AllowlistMiddleware (Host + Origin allowlists, CORS)
      -> SecurityHeaders
        -> /health, /healthz             (unauthenticated liveness; Cloud Run reserves /healthz,
                                          so use /health there)
        -> /console/...                  (static test pages, optional)
        -> /mcp                          (MCP Streamable HTTP; Entra bearer auth when enabled)
        -> /.well-known/oauth-protected-resource/...   (OAuth metadata for MCP clients)
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit

from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .config import AuthMode, Settings
from .registration import RegistrationService, build_registration_service
from .security import AllowlistMiddleware, EntraTokenVerifier
from .services import SharePointService, build_service
from .services.list_write import ListWriteService, build_list_write_service
from .tools import register_list_write_tools, register_registration_tools, register_sharepoint_tools

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "web" / "static"

INSTRUCTIONS = """\
Tools for reading Microsoft SharePoint Online through Microsoft Graph.
Typical flow: sharepoint_list_sites -> sharepoint_list_lists(site) -> sharepoint_list_items(site, list)
-> sharepoint_get_item(site, list, item_id). Sites can be referenced by URL, Graph site id or 'root'.
Results are paginated: pass next_page_token back as page_token. The sharepoint_list_*/get_* tools
are read-only.
"""

REGISTRATION_INSTRUCTIONS = """
Guest registration (registration_* tools, need the registration role): registration_onboard_learner
invites a learner and gives read access to the course catalog site in one call. Use
registration_find_guest to check status, registration_grant_site_access / registration_revoke_site_access
for other managed sites. All are idempotent. Only external guests are managed, never staff accounts.
"""

LIST_WRITE_INSTRUCTIONS = """
List writes (sharepoint_create_item / sharepoint_update_item / sharepoint_delete_item, need the list
write role) work only on the writable sites named in their descriptions. Read a list first with
sharepoint_list_items to learn its column internal names. Creating is not idempotent (a unique
column turns a duplicate into error code conflict). Updates need the item's etag from your last read
(stale: preconditionFailed, read again). Deletes only in the lists named in the delete tool.
"""


def resource_server_url(settings: Settings) -> str:
    base = settings.public_base_url.rstrip("/") or f"http://{settings.host}:{settings.port}"
    return base + settings.mcp_path


def create_mcp_server(
    settings: Settings,
    service: SharePointService,
    *,
    token_verifier: TokenVerifier | None = None,
    registration: RegistrationService | None = None,
    list_writer: ListWriteService | None = None,
) -> MCPServer:
    auth: AuthSettings | None = None
    if settings.auth_mode is AuthMode.ENTRA:
        verifier = token_verifier or EntraTokenVerifier.from_settings(settings)
        tenant = settings.effective_allowed_tenant_ids[0]
        required = getattr(verifier, "full_scope", None)
        auth = AuthSettings(
            issuer_url=f"{settings.graph_authority_host.rstrip('/')}/{tenant}/v2.0",
            resource_server_url=resource_server_url(settings),
            required_scopes=[required] if required else None,
            validate_token_resource=False,  # the verifier checks the audience itself
        )
        token_verifier = verifier
    else:
        token_verifier = None

    mcp = MCPServer(
        name="mcp-sharepoint",
        title="SharePoint Online",
        instructions=INSTRUCTIONS
        + (REGISTRATION_INSTRUCTIONS if settings.registration_enabled else "")
        + (LIST_WRITE_INSTRUCTIONS if settings.list_write_enabled else ""),
        version=__version__,
        token_verifier=token_verifier,
        auth=auth,
        log_level=settings.log_level.upper(),
    )
    register_sharepoint_tools(mcp, service, max_page_size=settings.max_page_size)
    if settings.registration_enabled:
        register_registration_tools(
            mcp,
            registration or build_registration_service(settings),
            role=settings.registration_role,
            require_role=settings.auth_mode is AuthMode.ENTRA,
        )
    if settings.list_write_enabled:
        register_list_write_tools(
            mcp,
            list_writer or build_list_write_service(settings, service),
            role=settings.list_write_role,
            require_role=settings.auth_mode is AuthMode.ENTRA,
        )
    return mcp


class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                ]
                if scope["path"].startswith("/console"):
                    headers.append(
                        (
                            b"content-security-policy",
                            b"default-src 'self'; style-src 'self'; script-src 'self'; "
                            b"connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
                        )
                    )
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _effective_origins(settings: Settings) -> list[str]:
    origins = list(settings.allowed_origins)
    if settings.public_base_url:
        parts = urlsplit(settings.public_base_url)
        own = f"{parts.scheme}://{parts.netloc}".lower()
        if own not in origins:
            origins.append(own)  # the test console calls /mcp from the server's own origin
    return origins


def create_app(
    settings: Settings | None = None,
    *,
    service: SharePointService | None = None,
    token_verifier: TokenVerifier | None = None,
    registration: RegistrationService | None = None,
    list_writer: ListWriteService | None = None,
) -> ASGIApp:
    settings = settings or Settings()
    service = service or build_service(settings)
    if settings.registration_enabled and registration is None:
        registration = build_registration_service(settings)
    if settings.list_write_enabled and list_writer is None:
        list_writer = build_list_write_service(settings, service)
    mcp = create_mcp_server(
        settings,
        service,
        token_verifier=token_verifier,
        registration=registration,
        list_writer=list_writer,
    )
    mcp_app = mcp.streamable_http_app(
        streamable_http_path=settings.mcp_path,
        stateless_http=True,  # horizontally scalable on Cloud Run; no sticky sessions
        json_response=True,
        # Host/Origin checks are done by AllowlistMiddleware with wildcard-domain support.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host=settings.host,
    )

    async def healthz(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    async def console_info(request: Request) -> JSONResponse:
        tools = await mcp.list_tools()
        return JSONResponse(
            {
                "server": "mcp-sharepoint",
                "version": __version__,
                "mcp_endpoint": settings.mcp_path,
                "tools": [t.name for t in tools],
                "config": settings.public_summary(),
            }
        )

    routes: list[Route | Mount] = [Route("/health", healthz), Route("/healthz", healthz)]
    if settings.enable_console:
        routes += [
            Route("/console", lambda r: RedirectResponse("/console/")),
            Route("/console/api/info", console_info),
            Mount("/console", app=StaticFiles(directory=STATIC_DIR, html=True), name="console"),
        ]
    routes.append(Mount("/", app=mcp_app))

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        logger.info(
            "Starting mcp-sharepoint %s",
            __version__,
            extra={"config": settings.public_summary()},
        )
        try:
            async with mcp_app.router.lifespan_context(mcp_app):
                yield
        finally:
            await service.aclose()
            if registration is not None:
                await registration.aclose()
            if list_writer is not None:
                await list_writer.aclose()

    app = Starlette(routes=routes, lifespan=lifespan)
    return AllowlistMiddleware(
        SecurityHeaders(app),
        allowed_origins=_effective_origins(settings),
        allowed_hosts=settings.allowed_hosts,
        exempt_paths={"/health", "/healthz"},
    )
