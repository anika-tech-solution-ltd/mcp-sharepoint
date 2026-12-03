from __future__ import annotations

from typing import Protocol

from ..models import ItemsPage, ListItem, ListsPage, SiteDetail, SitesPage


class SharePointService(Protocol):
    """The operations behind the MCP tools. Implemented by the Graph and fake backends."""

    async def list_sites(self, search: str, top: int, page_token: str | None) -> SitesPage: ...

    async def get_site(self, site: str) -> SiteDetail: ...

    async def list_lists(
        self, site: str, include_hidden: bool, top: int, page_token: str | None
    ) -> ListsPage: ...

    async def list_items(
        self,
        site: str,
        list_ref: str,
        *,
        top: int,
        filter: str | None,
        order_by: str | None,
        fields: list[str] | None,
        page_token: str | None,
    ) -> ItemsPage: ...

    async def get_item(self, site: str, list_ref: str, item_id: str) -> ListItem: ...

    async def aclose(self) -> None: ...
