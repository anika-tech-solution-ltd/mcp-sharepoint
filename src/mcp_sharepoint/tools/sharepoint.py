"""MVP read-only SharePoint tools.

Adding a tool? Follow docs/ADDING_A_TOOL.md - it lists the tests, fixtures, regression
scenarios and snapshot updates every new tool needs.
"""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from ..audit import run_tool
from ..models import ItemsPage, ListItem, ListsPage, SiteDetail, SitesPage
from ..services.base import SharePointService

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)

SiteRef = Annotated[
    str,
    Field(
        description=(
            "The site: 'root' for the tenant home site, a Graph site id "
            "('contoso.sharepoint.com,<guid>,<guid>') or a SharePoint URL "
            "('https://contoso.sharepoint.com/sites/hr')."
        ),
        min_length=1,
        max_length=1000,
    ),
]
ListRef = Annotated[
    str,
    Field(description="The list or library: its id (GUID) or its title, e.g. 'Documents'.", min_length=1),
]
PageToken = Annotated[
    str | None,
    Field(description="Opaque token from a previous call's next_page_token. Omit for the first page."),
]


def register_sharepoint_tools(
    mcp: MCPServer, service: SharePointService, *, max_page_size: int = 200
) -> None:
    # NB: this module must not use `from __future__ import annotations`; the SDK evaluates the
    # annotations below to build JSON schemas, and `Top` is local to this function.
    Top = Annotated[int, Field(ge=1, le=max_page_size, description=f"Page size (1-{max_page_size}).")]

    @mcp.tool(
        name="sharepoint_list_sites",
        title="List SharePoint sites",
        description=(
            "Search the SharePoint sites the server can access. Use search='*' to list all. "
            "Returns site ids to pass to the other sharepoint_* tools."
        ),
        annotations=READ_ONLY,
    )
    async def sharepoint_list_sites(
        search: Annotated[
            str, Field(description="Keyword to match site names; '*' for all.", max_length=255)
        ] = "*",
        top: Top = 25,
        page_token: PageToken = None,
    ) -> Annotated[CallToolResult, SitesPage]:
        args = {"search": search, "top": top, "page_token": page_token}
        return await run_tool(
            "sharepoint_list_sites", args, lambda: service.list_sites(search, top, page_token)
        )

    @mcp.tool(
        name="sharepoint_get_site",
        title="Get SharePoint site",
        description="Get metadata for one SharePoint site (title, URL, description, dates).",
        annotations=READ_ONLY,
    )
    async def sharepoint_get_site(site: SiteRef) -> Annotated[CallToolResult, SiteDetail]:
        return await run_tool("sharepoint_get_site", {"site": site}, lambda: service.get_site(site))

    @mcp.tool(
        name="sharepoint_list_lists",
        title="List lists and libraries",
        description="List the lists and document libraries in a SharePoint site.",
        annotations=READ_ONLY,
    )
    async def sharepoint_list_lists(
        site: SiteRef,
        include_hidden: Annotated[bool, Field(description="Include hidden/system lists.")] = False,
        top: Top = 100,
        page_token: PageToken = None,
    ) -> Annotated[CallToolResult, ListsPage]:
        args = {"site": site, "include_hidden": include_hidden, "top": top, "page_token": page_token}
        return await run_tool(
            "sharepoint_list_lists", args, lambda: service.list_lists(site, include_hidden, top, page_token)
        )

    @mcp.tool(
        name="sharepoint_list_items",
        title="Query list items",
        description=(
            "Read items from a SharePoint list or library, with optional OData filter and ordering on "
            "columns, e.g. filter=\"fields/Status eq 'Published'\", order_by='fields/Modified desc'. "
            "Use 'fields' to return only specific columns (internal names)."
        ),
        annotations=READ_ONLY,
    )
    async def sharepoint_list_items(
        site: SiteRef,
        list: ListRef,
        filter: Annotated[
            str | None, Field(description="OData $filter on fields/<Column>.", max_length=2000)
        ] = None,
        order_by: Annotated[
            str | None, Field(description="OData $orderby, e.g. 'fields/Title asc'.", max_length=500)
        ] = None,
        fields: Annotated[
            list[str] | None, Field(description="Column internal names to return.", max_length=50)
        ] = None,
        top: Top = 25,
        page_token: PageToken = None,
    ) -> Annotated[CallToolResult, ItemsPage]:
        args = {
            "site": site,
            "list": list,
            "filter": filter,
            "order_by": order_by,
            "fields": fields,
            "top": top,
            "page_token": page_token,
        }
        return await run_tool(
            "sharepoint_list_items",
            args,
            lambda: service.list_items(
                site,
                list,
                top=top,
                filter=filter,
                order_by=order_by,
                fields=fields,
                page_token=page_token,
            ),
        )

    @mcp.tool(
        name="sharepoint_get_item",
        title="Get list item",
        description="Read a single SharePoint list item, with all its column values.",
        annotations=READ_ONLY,
    )
    async def sharepoint_get_item(
        site: SiteRef,
        list: ListRef,
        item_id: Annotated[str, Field(description="Numeric list item id, e.g. '42'.", pattern=r"^\d{1,10}$")],
    ) -> Annotated[CallToolResult, ListItem]:
        args = {"site": site, "list": list, "item_id": item_id}
        return await run_tool("sharepoint_get_item", args, lambda: service.get_item(site, list, item_id))
