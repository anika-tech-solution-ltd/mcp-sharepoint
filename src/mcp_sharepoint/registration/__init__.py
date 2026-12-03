"""Guest registration: invite external learners and manage their read access to managed sites.

Used by the MCP server's ``registration_*`` tools and by the onboarding worker. Writes go
through a separate Entra app (certificate auth), never the MCP server's read app.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from ..config import Backend, Settings
from ..graph import GraphClient, MsalTokenProvider
from .directory import GraphDirectory, SharePointSiteAccess
from .fakes import FakeDirectory, FakeSiteAccess
from .models import DirectoryUser
from .service import RegistrationService

__all__ = ["RegistrationService", "build_registration_service", "fake_registration_service"]


def _blocked_domains(settings: Settings) -> list[str]:
    # Staff domains (who may use the server) are never invited as guests.
    return list(
        dict.fromkeys([*settings.registration_blocked_email_domains, *settings.allowed_email_domains])
    )


def fake_registration_service(settings: Settings) -> RegistrationService:
    """In-memory directory with one existing guest and one staff member, for dev and tests."""
    sites = settings.registration_managed_sites
    guest = DirectoryUser(
        "guest-existing",
        "learner_example.com#EXT#@contoso.onmicrosoft.com",
        "Guest",
        mail="learner@example.com",
        invitation_state="Accepted",
        account_enabled=True,
        created="2026-11-01T10:00:00Z",
    )
    member = DirectoryUser("member-1", "admin@contoso.com", "Member", mail="admin@contoso.com")
    # A member whose mail is outside the staff domains (e.g. a contractor with an external address).
    contractor = DirectoryUser("member-2", "sam@contoso.com", "Member", mail="sam@partner.example")
    directory = FakeDirectory(
        {"learner@example.com": guest, "admin@contoso.com": member, "sam@partner.example": contractor}
    )
    site_access = FakeSiteAccess()
    site_access.visitors[sites[0]] = {guest.user_principal_name}
    return RegistrationService(
        directory,
        site_access,
        managed_sites=sites,
        redirect_url=settings.registration_redirect_url,
        blocked_email_domains=_blocked_domains(settings),
    )


def build_registration_service(settings: Settings) -> RegistrationService:
    if settings.backend is Backend.FAKE:
        return fake_registration_service(settings)

    pem = settings.registration_client_certificate_pem.get_secret_value()

    def tokens(scope: str) -> MsalTokenProvider:
        return MsalTokenProvider(
            tenant_id=settings.tenant_id,
            client_id=settings.registration_client_id,
            certificate_pem=pem,
            authority_host=settings.graph_authority_host,
            scopes=[scope],
        )

    graph = GraphClient(
        tokens("https://graph.microsoft.com/.default"),
        base_url=settings.graph_base_url,
        timeout=settings.graph_timeout_seconds,
        max_retries=settings.graph_max_retries,
    )
    sharepoint_tokens: dict[str, MsalTokenProvider] = {}
    site_clients: dict[str, GraphClient] = {}
    for site in settings.registration_managed_sites:
        origin = "https://" + urlsplit(site).netloc.lower()
        provider = sharepoint_tokens.setdefault(origin, tokens(f"{origin}/.default"))
        site_clients[site] = GraphClient(
            provider,
            base_url=f"{site}/_api",
            timeout=settings.graph_timeout_seconds,
            max_retries=settings.graph_max_retries,
        )
    return RegistrationService(
        GraphDirectory(graph, send_invitation_email=settings.registration_send_invitation_email),
        SharePointSiteAccess(site_clients),
        managed_sites=settings.registration_managed_sites,
        redirect_url=settings.registration_redirect_url,
        blocked_email_domains=_blocked_domains(settings),
        closers=[graph.aclose, *(c.aclose for c in site_clients.values())],
    )
