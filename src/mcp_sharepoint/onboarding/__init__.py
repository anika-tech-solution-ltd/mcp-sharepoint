"""Guest onboarding: Shopify registrations become Entra guests with read access to the catalog site.

Separate from the MCP server (own Entra app, own Cloud Run job) but shares the Graph layer.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from ..graph import GraphClient, MsalTokenProvider
from ..registration.directory import GraphDirectory, SharePointSiteAccess
from .config import OnboardingBackend, OnboardingSettings
from .fakes import FakeCustomerSource, FakeDirectory, FakeSiteAccess
from .shopify import ShopifyClient
from .worker import OnboardingWorker

__all__ = ["OnboardingSettings", "OnboardingWorker", "build_worker"]


@asynccontextmanager
async def build_worker(settings: OnboardingSettings) -> AsyncIterator[OnboardingWorker]:
    """Assemble a worker for the configured backend and close its HTTP clients afterwards."""
    if settings.backend is OnboardingBackend.FAKE:
        yield OnboardingWorker(settings, FakeCustomerSource(), FakeDirectory(), FakeSiteAccess())
        return

    pem = settings.client_certificate_pem.get_secret_value()

    def tokens(scope: str) -> MsalTokenProvider:
        return MsalTokenProvider(
            tenant_id=settings.tenant_id,
            client_id=settings.client_id,
            certificate_pem=pem,
            authority_host=settings.authority_host,
            scopes=[scope],
        )

    site = settings.catalog_site_url
    sharepoint_origin = "https://" + urlsplit(site).netloc
    graph = GraphClient(tokens("https://graph.microsoft.com/.default"), base_url=settings.graph_base_url)
    sharepoint = GraphClient(tokens(f"{sharepoint_origin}/.default"), base_url=f"{site}/_api")
    shopify = ShopifyClient(
        shop=settings.shopify_shop,
        api_version=settings.shopify_api_version,
        client_id=settings.shopify_client_id,
        client_secret=settings.shopify_client_secret.get_secret_value(),
        access_token=settings.shopify_access_token.get_secret_value(),
        phone_metafield=settings.phone_verified_metafield,
    )
    try:
        yield OnboardingWorker(
            settings,
            shopify,
            GraphDirectory(graph, send_invitation_email=settings.send_invitation_email),
            SharePointSiteAccess({site: sharepoint}),
        )
    finally:
        await shopify.aclose()
        await graph.aclose()
        await sharepoint.aclose()
