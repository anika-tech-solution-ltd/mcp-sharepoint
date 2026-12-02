from __future__ import annotations

from ..config import Backend, Settings
from ..graph import GraphClient, MsalTokenProvider
from .base import SharePointService
from .fake_service import FakeSharePointService
from .graph_service import GraphSharePointService


def build_service(settings: Settings) -> SharePointService:
    if settings.backend is Backend.FAKE:
        return FakeSharePointService()
    tokens = MsalTokenProvider(
        tenant_id=settings.tenant_id,
        client_id=settings.graph_client_id,
        client_secret=settings.graph_client_secret.get_secret_value(),
        authority_host=settings.graph_authority_host,
    )
    graph = GraphClient(
        tokens,
        base_url=settings.graph_base_url,
        timeout=settings.graph_timeout_seconds,
        max_retries=settings.graph_max_retries,
    )
    strict = settings.list_write_site_urls if settings.list_write_enabled else []
    return GraphSharePointService(graph, strict_filter_sites=strict)


__all__ = ["FakeSharePointService", "GraphSharePointService", "SharePointService", "build_service"]
