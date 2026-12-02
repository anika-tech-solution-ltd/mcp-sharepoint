"""Create, update and delete SharePoint list items on a fixed set of sites.

Behind the ``sharepoint_*_item`` write tools. Rules enforced here, whatever the caller asks:

* only the sites in MCPSP_LIST_WRITE_SITES can be written to
* items only: no list, column, site or permission changes
* field names must be column internal names; values must be plain JSON values (text, numbers,
  booleans, null, or a list of those for multi-value columns). Lookup / person columns are set
  with ``<Column>LookupId``; multi-value ones also need ``<Column>@odata.type``.

Writes go through the separate write app (certificate), which has a Sites.Selected "write" grant
on these sites only.
"""

from __future__ import annotations

import re
from typing import Any, Protocol

from pydantic import BaseModel

from ..config import Backend, Settings
from ..graph import GraphClient, MsalTokenProvider
from ..graph.errors import InvalidInputError, NotFoundError
from ..models import ListItem
from .graph_service import _list_item
from .identifiers import item_segment, list_segment, site_path

MAX_FIELDS = 100
MAX_TEXT = 65_536
MAX_MULTI = 500
_FIELD_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,254}(@odata\.type)?$")
_ODATA_TYPE = re.compile(r"^Collection\(Edm\.(String|Int32|Int64|Double|Boolean)\)$")
_SCALAR = (str, int, float, bool)


class ItemDeleted(BaseModel):
    site_url: str
    list: str
    item_id: str
    deleted: bool  # False if the item did not exist (already deleted)


class ListStore(Protocol):
    async def create(self, site_url: str, list_seg: str, fields: dict[str, Any]) -> dict[str, Any]: ...

    async def update(
        self, site_url: str, list_seg: str, item_seg: str, fields: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def delete(self, site_url: str, list_seg: str, item_seg: str) -> bool: ...

    async def aclose(self) -> None: ...


def validate_fields(fields: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(fields, dict) or not fields:
        raise InvalidInputError("fields must be a non-empty object of column internal name -> value")
    if len(fields) > MAX_FIELDS:
        raise InvalidInputError(f"at most {MAX_FIELDS} fields per call")
    for key, value in fields.items():
        if not isinstance(key, str) or not _FIELD_KEY.match(key):
            raise InvalidInputError(
                f"Invalid field name {key!r}: use the column's internal name (letters, digits, _)"
            )
        if key.endswith("@odata.type"):
            if not isinstance(value, str) or not _ODATA_TYPE.match(value):
                raise InvalidInputError(f"{key} must be e.g. 'Collection(Edm.String)'")
            continue
        if isinstance(value, list):
            if len(value) > MAX_MULTI or not all(isinstance(v, _SCALAR) for v in value):
                raise InvalidInputError(f"{key}: a list may only hold text, numbers or booleans")
            continue
        if value is not None and not isinstance(value, _SCALAR):
            raise InvalidInputError(
                f"{key}: values must be text, numbers, booleans, null or a list (no nested objects)"
            )
        if isinstance(value, str) and len(value) > MAX_TEXT:
            raise InvalidInputError(f"{key}: text longer than {MAX_TEXT} characters")
    return fields


class ListWriteService:
    def __init__(self, store: ListStore, sites: list[str]) -> None:
        if not sites:
            raise ValueError("at least one list write site is required")
        self.store = store
        self.sites = sites

    def _site(self, site_url: str | None) -> str:
        if not site_url:
            return self.sites[0]
        wanted = site_url.strip().rstrip("/").lower()
        for site in self.sites:
            if site.lower() == wanted:
                return site
        raise InvalidInputError(
            "List writes are not enabled for that site. Writable sites: " + ", ".join(self.sites)
        )

    async def create_item(self, site_url: str | None, list_ref: str, fields: dict[str, Any]) -> ListItem:
        site = self._site(site_url)
        raw = await self.store.create(site, list_segment(list_ref), validate_fields(fields))
        return _list_item(raw)

    async def update_item(
        self, site_url: str | None, list_ref: str, item_id: str, fields: dict[str, Any]
    ) -> ListItem:
        site = self._site(site_url)
        fields = validate_fields(fields)
        raw = await self.store.update(site, list_segment(list_ref), item_segment(item_id), fields)
        return _list_item(raw)

    async def delete_item(self, site_url: str | None, list_ref: str, item_id: str) -> ItemDeleted:
        site = self._site(site_url)
        item = item_segment(item_id)
        deleted = await self.store.delete(site, list_segment(list_ref), item)
        return ItemDeleted(site_url=site, list=list_ref, item_id=item, deleted=deleted)

    async def aclose(self) -> None:
        await self.store.aclose()


class GraphListStore:
    """Microsoft Graph: POST/PATCH/DELETE sites/{id}/lists/{list}/items."""

    def __init__(self, graph: GraphClient) -> None:
        self._graph = graph
        self._site_ids: dict[str, str] = {}

    async def _items(self, site_url: str, list_seg: str) -> str:
        key = site_url.lower()
        if key not in self._site_ids:
            raw = await self._graph.get(site_path(site_url), params={"$select": "id"})
            self._site_ids[key] = raw["id"]
        return f"sites/{self._site_ids[key]}/lists/{list_seg}/items"

    async def create(self, site_url: str, list_seg: str, fields: dict[str, Any]) -> dict[str, Any]:
        return await self._graph.post(
            await self._items(site_url, list_seg), json={"fields": fields}, idempotent=False
        )

    async def update(
        self, site_url: str, list_seg: str, item_seg: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        path = f"{await self._items(site_url, list_seg)}/{item_seg}"
        await self._graph.patch(f"{path}/fields", json=fields)
        return await self._graph.get(path, params={"$expand": "fields"})

    async def list_names(self, site_url: str) -> list[str]:
        """Visible lists (not libraries) on the site, for the setup check."""
        await self._items(site_url, "x")  # resolves and caches the site id
        data = await self._graph.get(
            f"sites/{self._site_ids[site_url.lower()]}/lists",
            params={"$select": "displayName,list", "$top": 200},
        )
        return sorted(
            raw.get("displayName", "")
            for raw in data.get("value", [])
            if not (raw.get("list") or {}).get("hidden")
            and (raw.get("list") or {}).get("template") != "documentLibrary"
        )

    async def delete(self, site_url: str, list_seg: str, item_seg: str) -> bool:
        try:
            await self._graph.delete(f"{await self._items(site_url, list_seg)}/{item_seg}")
        except NotFoundError:
            return False
        return True

    async def aclose(self) -> None:
        await self._graph.aclose()


class FakeListStore:
    """In memory, for dev and tests. Each writable site has the lists in ``lists``."""

    def __init__(self, lists: tuple[str, ...] = ("Registrations", "Enrolments")) -> None:
        self.lists = {name.lower(): name for name in lists}
        self.items: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self._next = 1

    def _list(self, site_url: str, list_seg: str) -> tuple[tuple[str, str], str]:
        from urllib.parse import unquote

        name = unquote(list_seg)
        if name.lower() not in self.lists:
            raise NotFoundError(f"List '{name}' does not exist on {site_url}.")
        return (site_url.lower(), name.lower()), self.lists[name.lower()]

    def _raw(self, site_url: str, list_name: str, item_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item_id,
            "webUrl": f"{site_url}/Lists/{list_name}/DispForm.aspx?ID={item_id}",
            "createdDateTime": "2026-12-02T10:00:00Z",
            "lastModifiedDateTime": "2026-12-02T10:00:00Z",
            "createdBy": {"application": {"displayName": "AnikaTech MCP Registration"}},
            "fields": {**fields, "id": item_id},
        }

    async def create(self, site_url: str, list_seg: str, fields: dict[str, Any]) -> dict[str, Any]:
        key, name = self._list(site_url, list_seg)
        item_id = str(self._next)
        self._next += 1
        stored = {k: v for k, v in fields.items() if not k.endswith("@odata.type")}
        self.items.setdefault(key, {})[item_id] = stored
        return self._raw(site_url, name, item_id, stored)

    async def update(
        self, site_url: str, list_seg: str, item_seg: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        key, name = self._list(site_url, list_seg)
        stored = self.items.get(key, {}).get(item_seg)
        if stored is None:
            raise NotFoundError(f"Item {item_seg} does not exist in '{name}'.")
        stored.update({k: v for k, v in fields.items() if not k.endswith("@odata.type")})
        return self._raw(site_url, name, item_seg, stored)

    async def list_names(self, site_url: str) -> list[str]:
        return sorted(self.lists.values())

    async def delete(self, site_url: str, list_seg: str, item_seg: str) -> bool:
        key, _ = self._list(site_url, list_seg)
        return self.items.get(key, {}).pop(item_seg, None) is not None

    async def aclose(self) -> None:
        return None


def build_list_write_service(settings: Settings) -> ListWriteService:
    sites = settings.list_write_site_urls
    if settings.backend is Backend.FAKE:
        return ListWriteService(FakeListStore(), sites)
    tokens = MsalTokenProvider(
        tenant_id=settings.tenant_id,
        client_id=settings.registration_client_id,
        certificate_pem=settings.registration_client_certificate_pem.get_secret_value(),
        authority_host=settings.graph_authority_host,
    )
    graph = GraphClient(
        tokens,
        base_url=settings.graph_base_url,
        timeout=settings.graph_timeout_seconds,
        max_retries=settings.graph_max_retries,
    )
    return ListWriteService(GraphListStore(graph), sites)
