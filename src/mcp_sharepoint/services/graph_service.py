"""SharePoint operations implemented against Microsoft Graph v1.0."""

from __future__ import annotations

from typing import Any

from ..graph.client import GraphClient
from ..models import ItemsPage, ListItem, ListsPage, ListSummary, SiteDetail, SitesPage, SiteSummary
from .identifiers import field_names, item_segment, list_segment, site_path

# Graph refuses $filter / $orderby on non-indexed columns unless the caller opts in.
_NON_INDEXED_PREFER = "HonorNonIndexedQueriesWarningMayFailRandomly"


def _who(identity_set: dict[str, Any] | None) -> str | None:
    if not identity_set:
        return None
    user = identity_set.get("user") or identity_set.get("application") or {}
    return user.get("email") or user.get("displayName")


def _site_summary(raw: dict[str, Any], model: type[SiteSummary] = SiteSummary, **extra: Any) -> Any:
    return model(
        id=raw["id"],
        name=raw.get("name"),
        display_name=raw.get("displayName"),
        web_url=raw.get("webUrl"),
        description=raw.get("description"),
        created=raw.get("createdDateTime"),
        last_modified=raw.get("lastModifiedDateTime"),
        **extra,
    )


def _list_summary(raw: dict[str, Any]) -> ListSummary:
    info = raw.get("list") or {}
    template = info.get("template")
    return ListSummary(
        id=raw["id"],
        name=raw.get("name"),
        display_name=raw.get("displayName"),
        description=raw.get("description"),
        web_url=raw.get("webUrl"),
        template=template,
        is_document_library=template == "documentLibrary",
        hidden=bool(info.get("hidden", False)),
        created=raw.get("createdDateTime"),
        last_modified=raw.get("lastModifiedDateTime"),
    )


def _list_item(raw: dict[str, Any]) -> ListItem:
    fields = dict(raw.get("fields") or {})
    # The item eTag and the fields @odata.etag are the same value; Graph accepts either as If-Match.
    field_etag = fields.pop("@odata.etag", None)
    return ListItem(
        id=str(raw["id"]),
        web_url=raw.get("webUrl"),
        content_type=(raw.get("contentType") or {}).get("name"),
        created=raw.get("createdDateTime"),
        created_by=_who(raw.get("createdBy")),
        last_modified=raw.get("lastModifiedDateTime"),
        last_modified_by=_who(raw.get("lastModifiedBy")),
        etag=raw.get("eTag") or field_etag,
        fields=fields,
    )


class GraphSharePointService:
    def __init__(self, graph: GraphClient, *, strict_filter_sites: list[str] | None = None) -> None:
        self._graph = graph
        # Sites (by URL) where a filter or sort on a non-indexed column must fail rather than be
        # allowed with the "may fail randomly" header: the list write (records) sites.
        self._strict_sites = {s.strip().rstrip("/").lower() for s in strict_filter_sites or []}

    def _allow_non_indexed(self, site: str) -> bool:
        return site.strip().rstrip("/").lower() not in self._strict_sites

    async def aclose(self) -> None:
        await self._graph.aclose()

    async def _page(self, path: str, params: dict[str, Any], page_token: str | None, **kw: Any) -> dict:
        if page_token:
            # The token is the Graph @odata.nextLink. GraphClient refuses non-Graph URLs.
            return await self._graph.get(page_token, **kw)
        return await self._graph.get(path, params=params, **kw)

    async def list_sites(self, search: str, top: int, page_token: str | None) -> SitesPage:
        data = await self._page("sites", {"search": search or "*", "$top": top}, page_token)
        return SitesPage(
            sites=[_site_summary(s) for s in data.get("value", [])],
            next_page_token=data.get("@odata.nextLink"),
        )

    async def get_site(self, site: str) -> SiteDetail:
        raw = await self._graph.get(site_path(site))
        return _site_summary(
            raw,
            SiteDetail,
            hostname=(raw.get("siteCollection") or {}).get("hostname"),
            is_root="root" in raw,
            is_personal_site=bool(raw.get("isPersonalSite", False)),
        )

    async def _site_id(self, site: str) -> str:
        """Resolve URLs / 'root' to a canonical Graph site id (one extra call, only when needed)."""
        path = site_path(site)
        if ":" not in path and path != "sites/root":
            return path.removeprefix("sites/")
        raw = await self._graph.get(path, params={"$select": "id"})
        return raw["id"]

    async def list_lists(
        self, site: str, include_hidden: bool, top: int, page_token: str | None
    ) -> ListsPage:
        site_id = await self._site_id(site)
        params = {
            "$top": top,
            "$select": "id,name,displayName,description,webUrl,list,createdDateTime,lastModifiedDateTime",
        }
        data = await self._page(f"sites/{site_id}/lists", params, page_token)
        lists = [_list_summary(item) for item in data.get("value", [])]
        if not include_hidden:
            lists = [lst for lst in lists if not lst.hidden]
        return ListsPage(site_id=site_id, lists=lists, next_page_token=data.get("@odata.nextLink"))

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
    ) -> ItemsPage:
        site_id = await self._site_id(site)
        list_seg = list_segment(list_ref)
        fields = field_names(fields)
        expand = f"fields($select={','.join(fields)})" if fields else "fields"
        params: dict[str, Any] = {"$top": top, "$expand": expand}
        headers: dict[str, str] = {}
        if filter:
            params["$filter"] = filter
        if order_by:
            params["$orderby"] = order_by
        if (filter or order_by) and self._allow_non_indexed(site):
            headers["Prefer"] = _NON_INDEXED_PREFER
        data = await self._page(
            f"sites/{site_id}/lists/{list_seg}/items", params, page_token, headers=headers or None
        )
        return ItemsPage(
            site_id=site_id,
            list_id=list_ref,
            items=[_list_item(i) for i in data.get("value", [])],
            next_page_token=data.get("@odata.nextLink"),
        )

    async def get_item(self, site: str, list_ref: str, item_id: str) -> ListItem:
        site_id = await self._site_id(site)
        raw = await self._graph.get(
            f"sites/{site_id}/lists/{list_segment(list_ref)}/items/{item_segment(item_id)}",
            params={"$expand": "fields"},
        )
        return _list_item(raw)
