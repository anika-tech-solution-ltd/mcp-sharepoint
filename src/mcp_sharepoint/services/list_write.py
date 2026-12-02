"""Create, update and delete SharePoint list items on a fixed set of sites.

Behind the ``sharepoint_*_item`` write tools. Rules enforced here, whatever the caller asks, all
before any Graph call:

* only the sites in MCPSP_LIST_WRITE_SITES can be written to
* items only: no list, column, site or permission changes
* with a records schema (MCPSP_LIST_WRITE_SCHEMA_PATH): only its lists and columns, values of the
  column's type (see records_schema.py). Without one: any column internal name, plain JSON values
* updates need the item's etag (sent as If-Match): a stale etag fails with ``preconditionFailed``
* deletes only in MCPSP_LIST_WRITE_DELETABLE_LISTS (default: none), otherwise ``forbidden``
* a duplicate in a unique column fails with ``conflict`` and is never retried

Error messages and logs name columns, never their values.

Writes go through the separate write app (certificate), which has a Sites.Selected "write" grant
on these sites only.
"""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel

from ..config import Backend, Settings
from ..graph import GraphClient, MsalTokenProvider
from ..graph.errors import (
    ConflictError,
    ForbiddenError,
    GraphError,
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
)
from ..models import ListItem
from .graph_service import _list_item
from .identifiers import item_segment, list_segment, site_path
from .records_schema import RecordsSchema

if TYPE_CHECKING:
    from .fake_service import FakeSharePointService

MAX_FIELDS = 100
MAX_TEXT = 65_536
MAX_MULTI = 500
MAX_ETAG = 200
_FIELD_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,254}(@odata\.type)?$")
_ODATA_TYPE = re.compile(r"^Collection\(Edm\.(String|Int32|Int64|Double|Boolean)\)$")
_SCALAR = (str, int, float, bool)
DEFAULT_FAKE_LISTS = ("Registrations", "Enrolments")


class ItemDeleted(BaseModel):
    site_url: str
    list: str
    item_id: str
    deleted: bool  # False if the item did not exist (already deleted)


class ListStore(Protocol):
    async def create(self, site_url: str, list_seg: str, fields: dict[str, Any]) -> dict[str, Any]: ...

    async def update(
        self, site_url: str, list_seg: str, item_seg: str, fields: dict[str, Any], etag: str
    ) -> dict[str, Any]: ...

    async def delete(self, site_url: str, list_seg: str, item_seg: str, etag: str | None = None) -> bool: ...

    async def aclose(self) -> None: ...


def validate_fields(fields: dict[str, Any] | None) -> dict[str, Any]:
    """Generic checks, used when no records schema is configured."""
    if not isinstance(fields, dict) or not fields:
        raise InvalidInputError("fields must be a non-empty object of column internal name -> value")
    if len(fields) > MAX_FIELDS:
        raise InvalidInputError(f"at most {MAX_FIELDS} fields per call")
    for key, value in fields.items():
        if not isinstance(key, str) or not _FIELD_KEY.match(key):
            raise InvalidInputError(
                f"Invalid field name {str(key)[:80]!r}: use the column's internal name (letters, digits, _)"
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


def _etag(etag: str | None, *, required: bool) -> str | None:
    if etag is None or etag == "":
        if required:
            raise InvalidInputError("etag is required: pass the etag of the item as you last read it")
        return None
    if not isinstance(etag, str) or len(etag) > MAX_ETAG or any(c in etag for c in "\r\n"):
        raise InvalidInputError("etag must be the item's etag as returned by the read or write tools")
    return etag


def _sanitised(exc: GraphError) -> GraphError:
    """SharePoint's own 400 messages can quote the rejected value; keep only its code."""
    if exc.status == 400 and not isinstance(exc, InvalidInputError):
        return GraphError(
            f"SharePoint rejected the write ({exc.code}). Check the column names and value types.",
            status=400,
            code="invalidInput",
            request_id=exc.request_id,
        )
    return exc


class ListWriteService:
    def __init__(
        self,
        store: ListStore,
        sites: list[str],
        *,
        schema: RecordsSchema | None = None,
        deletable_lists: list[str] | None = None,
    ) -> None:
        if not sites:
            raise ValueError("at least one list write site is required")
        self.store = store
        self.sites = sites
        self.schema = schema
        self.deletable_lists = list(deletable_lists or [])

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

    def _checked(self, list_ref: str, fields: dict[str, Any], *, creating: bool) -> str:
        """Validate; return the list to address (the schema's title when there is a schema)."""
        if self.schema is None:
            validate_fields(fields)
            return list_ref
        return self.schema.validate(list_ref, fields, creating=creating).title

    def _list_title(self, list_ref: str) -> str:
        return self.schema.list_spec(list_ref).title if self.schema else list_ref

    async def create_item(self, site_url: str | None, list_ref: str, fields: dict[str, Any]) -> ListItem:
        site = self._site(site_url)
        title = self._checked(list_ref, fields, creating=True)
        try:
            raw = await self.store.create(site, list_segment(title), fields)
        except GraphError as exc:
            raise _sanitised(exc) from None
        return _list_item(raw)

    async def update_item(
        self,
        site_url: str | None,
        list_ref: str,
        item_id: str,
        fields: dict[str, Any],
        etag: str | None,
    ) -> ListItem:
        site = self._site(site_url)
        title = self._checked(list_ref, fields, creating=False)
        tag = _etag(etag, required=True)
        assert tag is not None
        try:
            raw = await self.store.update(site, list_segment(title), item_segment(item_id), fields, tag)
        except GraphError as exc:
            raise _sanitised(exc) from None
        return _list_item(raw)

    async def delete_item(
        self, site_url: str | None, list_ref: str, item_id: str, etag: str | None = None
    ) -> ItemDeleted:
        site = self._site(site_url)
        title = self._list_title(list_ref)
        if title.lower() not in {name.lower() for name in self.deletable_lists}:
            allowed = ", ".join(self.deletable_lists) or "none"
            raise ForbiddenError(f"Deleting items in '{title}' is not allowed. Deletable lists: {allowed}.")
        item = item_segment(item_id)
        tag = _etag(etag, required=False)
        try:
            deleted = await self.store.delete(site, list_segment(title), item, tag)
        except GraphError as exc:
            raise _sanitised(exc) from None
        return ItemDeleted(site_url=site, list=title, item_id=item, deleted=deleted)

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
        self, site_url: str, list_seg: str, item_seg: str, fields: dict[str, Any], etag: str
    ) -> dict[str, Any]:
        path = f"{await self._items(site_url, list_seg)}/{item_seg}"
        await self._graph.patch(f"{path}/fields", json=fields, headers={"If-Match": etag}, idempotent=False)
        # Read the item back for its new eTag and the standard item properties.
        return await self._graph.get(path, params={"$expand": "fields"})

    async def list_names(self, site_url: str, *, include_hidden: bool = False) -> list[str]:
        """Lists (not libraries) on the site, for the setup check."""
        await self._items(site_url, "x")  # resolves and caches the site id
        data = await self._graph.get(
            f"sites/{self._site_ids[site_url.lower()]}/lists",
            params={"$select": "displayName,list", "$top": 200},
        )
        return sorted(
            raw.get("displayName", "")
            for raw in data.get("value", [])
            if (include_hidden or not (raw.get("list") or {}).get("hidden"))
            and (raw.get("list") or {}).get("template") != "documentLibrary"
        )

    async def delete(self, site_url: str, list_seg: str, item_seg: str, etag: str | None = None) -> bool:
        headers = {"If-Match": etag} if etag else None
        try:
            await self._graph.delete(f"{await self._items(site_url, list_seg)}/{item_seg}", headers=headers)
        except NotFoundError:
            return False
        return True

    async def aclose(self) -> None:
        await self._graph.aclose()


class FakeListStore:
    """In memory, for dev and tests, sharing its data with the fake read backend.

    Each writable site is added to ``read`` with the schema's lists (or ``Registrations`` and
    ``Enrolments`` without a schema), so items written here show up in ``sharepoint_list_items``.
    Like SharePoint it enforces unique columns (``conflict``), changes the etag on every update and
    refuses a stale one (``preconditionFailed``), and refuses filters on non-indexed columns of
    schema lists.
    """

    def __init__(
        self,
        sites: list[str],
        *,
        read: FakeSharePointService | None = None,
        schema: RecordsSchema | None = None,
    ) -> None:
        from .fake_service import FakeSharePointService

        self.read = read if read is not None else FakeSharePointService()
        self._unique: dict[tuple[str, str], list[str]] = {}
        self._versions: dict[tuple[str, str, str], int] = {}
        self._next: dict[tuple[str, str], int] = {}
        for url in sites:
            if schema is None:
                specs = [(name, False, None, []) for name in DEFAULT_FAKE_LISTS]
            else:
                specs = [
                    (s.title, s.hidden, s.indexed_fields, s.unique_fields) for s in schema.lists.values()
                ]
            site = self.read.add_site(url, [(t, h, i) for t, h, i, _ in specs])
            for title, _, _, unique in specs:
                lst = self.read._resolve_list(site["id"], title)
                self._unique[(site["id"], lst["id"])] = unique

    def _target(self, site_url: str, list_seg: str) -> tuple[tuple[str, str], dict[str, Any], list]:
        from urllib.parse import unquote

        site = self.read._resolve_site(site_url)
        lst = self.read._resolve_list(site["id"], unquote(list_seg))
        key = (site["id"], lst["id"])
        return key, lst, self.read._data["items"].setdefault(key, [])

    def _check_unique(
        self, key: tuple[str, str], rows: list, fields: dict[str, Any], own: str | None
    ) -> None:
        for name in self._unique.get(key, []):
            value = fields.get(name)
            if value is None:
                continue
            if any(r["fields"].get(name) == value and r["id"] != own for r in rows):
                raise ConflictError()

    def _etag(self, key: tuple[str, str], item_id: str) -> str:
        version = self._versions.get((*key, item_id), 1)
        return f'"{uuid.uuid5(uuid.NAMESPACE_URL, f"{key}/{item_id}")},{version}"'

    @staticmethod
    def _graph_shape(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"],
            "webUrl": row["web_url"],
            "eTag": row["etag"],
            "createdDateTime": row["created"],
            "lastModifiedDateTime": row["last_modified"],
            "createdBy": {"application": {"displayName": row["created_by"]}},
            "lastModifiedBy": {"application": {"displayName": row["last_modified_by"]}},
            "contentType": {"name": row["content_type"]},
            "fields": dict(row["fields"]),
        }

    async def create(self, site_url: str, list_seg: str, fields: dict[str, Any]) -> dict[str, Any]:
        key, lst, rows = self._target(site_url, list_seg)
        values = {k: v for k, v in fields.items() if not k.endswith("@odata.type") and v is not None}
        self._check_unique(key, rows, values, None)
        number = self._next.get(key, max((int(r["id"]) for r in rows), default=0)) + 1
        self._next[key] = number
        item_id = str(number)
        self._versions[(*key, item_id)] = 1
        row = {
            "id": item_id,
            "web_url": f"{lst['web_url']}/DispForm.aspx?ID={item_id}",
            "content_type": "Item",
            "created": "2026-12-02T10:00:00Z",
            "created_by": "AnikaTech MCP Registration",
            "last_modified": "2026-12-02T10:00:00Z",
            "last_modified_by": "AnikaTech MCP Registration",
            "etag": self._etag(key, item_id),
            "fields": {**values, "id": item_id},
        }
        rows.append(row)
        return self._graph_shape(row)

    def _row(self, rows: list, item_seg: str, lst: dict[str, Any]) -> dict[str, Any]:
        for row in rows:
            if row["id"] == item_seg:
                return row
        raise NotFoundError(f"Item {item_seg} does not exist in '{lst['display_name']}'.")

    async def update(
        self, site_url: str, list_seg: str, item_seg: str, fields: dict[str, Any], etag: str
    ) -> dict[str, Any]:
        key, lst, rows = self._target(site_url, list_seg)
        row = self._row(rows, item_seg, lst)
        if etag != "*" and etag != row["etag"]:
            raise PreconditionFailedError()
        changes = {k: v for k, v in fields.items() if not k.endswith("@odata.type")}
        self._check_unique(key, rows, changes, item_seg)
        for name, value in changes.items():
            if value is None:
                row["fields"].pop(name, None)
            else:
                row["fields"][name] = value
        self._versions[(*key, item_seg)] = self._versions.get((*key, item_seg), 1) + 1
        row["etag"] = self._etag(key, item_seg)
        row["last_modified"] = "2026-12-02T10:05:00Z"
        return self._graph_shape(row)

    async def list_names(self, site_url: str, *, include_hidden: bool = False) -> list[str]:
        site = self.read._resolve_site(site_url)
        return sorted(
            lst["display_name"]
            for lst in self.read._data["lists"].get(site["id"], [])
            if include_hidden or not lst["hidden"]
        )

    async def delete(self, site_url: str, list_seg: str, item_seg: str, etag: str | None = None) -> bool:
        _, lst, rows = self._target(site_url, list_seg)
        try:
            row = self._row(rows, item_seg, lst)
        except NotFoundError:
            return False
        if etag and etag != "*" and etag != row["etag"]:
            raise PreconditionFailedError()
        rows.remove(row)
        return True

    async def aclose(self) -> None:
        return None


def build_list_write_service(settings: Settings, read: object | None = None) -> ListWriteService:
    """``read``: with the fake backend, the read service to share data with (so writes are visible)."""
    from .fake_service import FakeSharePointService

    sites = settings.list_write_site_urls
    schema = settings.list_write_schema
    deletable = settings.list_write_deletable_lists
    if settings.backend is Backend.FAKE:
        shared = read if isinstance(read, FakeSharePointService) else None
        store = FakeListStore(sites, read=shared, schema=schema)
        return ListWriteService(store, sites, schema=schema, deletable_lists=deletable)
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
    return ListWriteService(GraphListStore(graph), sites, schema=schema, deletable_lists=deletable)
