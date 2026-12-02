"""List item write tools. Registered only when MCPSP_LIST_WRITE_ENABLED=true.

Every call requires the caller's token to carry the app role MCPSP_LIST_WRITE_ROLE (default
``Lists.Write``), on top of the normal server access checks. Only the sites in
MCPSP_LIST_WRITE_SITES can be written to.

Adding a tool? Follow docs/ADDING_A_TOOL.md.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from ..audit import run_tool
from ..models import ListItem
from ..services.list_write import ItemDeleted, ListWriteService
from .roles import role_guard

CREATE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
# Not idempotent: a repeat with the same etag fails (preconditionFailed) once the first succeeded.
UPDATE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)

ListRef = Annotated[
    str,
    Field(
        description="The list: its title, e.g. 'Registrations', or its id (GUID).",
        min_length=1,
        max_length=255,
    ),
]
ItemId = Annotated[str, Field(description="Numeric list item id, e.g. '42'.", pattern=r"^\d{1,10}$")]
Etag = Annotated[
    str,
    Field(
        description="The item's etag from your last read (sharepoint_get_item / _list_items) or write. "
        "Sent as If-Match: if the item changed since, the call fails with preconditionFailed; "
        "read it again and retry.",
        min_length=1,
        max_length=200,
    ),
]
OptionalEtag = Annotated[
    str | None,
    Field(
        description="Optional: the item's etag. When given, the delete fails with preconditionFailed "
        "if the item changed since that read.",
        max_length=200,
    ),
]
Fields = Annotated[
    dict[str, Any],
    Field(
        description=(
            'Column internal name -> value, e.g. {"Title": "Asha Patel", '
            '"Email": "asha@example.com", "Status": "Registered"}. '
            "Use sharepoint_list_items to see a list's internal names; on a site with a records schema "
            "only that schema's columns and value types are accepted. "
            "Values: text, number, true/false, null, ISO dates as text ('2026-12-02T10:00:00Z'), or a list "
            "for multi-choice. Lookup/person columns: '<Column>LookupId': <id>. Multi-value columns also "
            "need '<Column>@odata.type': 'Collection(Edm.String)' (or Edm.Int32 for lookup ids)."
        ),
    ),
]


def _audit_args(**kwargs: Any) -> dict[str, Any]:
    # Log which columns were written, never their values (they can hold personal data).
    fields = kwargs.pop("fields", None)
    if fields is not None:
        kwargs["fields"] = sorted(fields) if isinstance(fields, dict) else "?"
    return kwargs


def register_list_write_tools(
    mcp: MCPServer, service: ListWriteService, *, role: str, require_role: bool
) -> None:
    sites = ", ".join(service.sites)
    deletable = ", ".join(service.deletable_lists) or "none (deletes are switched off)"
    guarded = role_guard(role, required=require_role, what="list write tools")
    SiteUrl = Annotated[
        str | None,
        Field(description=f"A writable site URL: {sites}. Omit for {service.sites[0]}.", max_length=1000),
    ]

    @mcp.tool(
        name="sharepoint_create_item",
        title="Create list item",
        description=(
            f"Add a new item to a SharePoint list on a writable site ({sites}). Returns the new item "
            "with its id and etag. Not idempotent: calling twice creates two items, unless a column "
            "is unique in the list: then the second call fails with error code conflict (never "
            "retried), which makes a unique column a safe first-writer-wins claim."
        ),
        annotations=CREATE,
    )
    async def sharepoint_create_item(
        list: ListRef, fields: Fields, site_url: SiteUrl = None
    ) -> Annotated[CallToolResult, ListItem]:
        args = _audit_args(site_url=site_url, list=list, fields=fields)
        return await run_tool(
            "sharepoint_create_item", args, guarded(lambda: service.create_item(site_url, list, fields))
        )

    @mcp.tool(
        name="sharepoint_update_item",
        title="Update list item",
        description=(
            "Change column values of an existing list item on a writable site, if it is unchanged "
            "since you read it (etag, sent as If-Match; otherwise error code preconditionFailed). "
            "Only the columns given change; null clears one. Returns the updated item with its new etag."
        ),
        annotations=UPDATE,
    )
    async def sharepoint_update_item(
        list: ListRef, item_id: ItemId, etag: Etag, fields: Fields, site_url: SiteUrl = None
    ) -> Annotated[CallToolResult, ListItem]:
        args = _audit_args(site_url=site_url, list=list, item_id=item_id, fields=fields)
        return await run_tool(
            "sharepoint_update_item",
            args,
            guarded(lambda: service.update_item(site_url, list, item_id, fields, etag)),
        )

    @mcp.tool(
        name="sharepoint_delete_item",
        title="Delete list item",
        description=(
            f"Delete a list item on a writable site. Only in these lists: {deletable}; any other "
            "list fails with error code forbidden. Deleting an item that no longer exists returns "
            "deleted=false. Treat deletes as permanent."
        ),
        annotations=DELETE,
    )
    async def sharepoint_delete_item(
        list: ListRef, item_id: ItemId, etag: OptionalEtag = None, site_url: SiteUrl = None
    ) -> Annotated[CallToolResult, ItemDeleted]:
        args = {"site_url": site_url, "list": list, "item_id": item_id}
        return await run_tool(
            "sharepoint_delete_item",
            args,
            guarded(lambda: service.delete_item(site_url, list, item_id, etag)),
        )
