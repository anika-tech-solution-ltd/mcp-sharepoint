"""Structured results returned by MCP tools.

These models define the tool *output schemas* that MCP clients see, so changing them is a
contract change: the regression pack snapshots them (tests/regression/snapshots).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class SiteSummary(BaseModel):
    id: str = Field(description="Graph site id: '{hostname},{site-collection-guid},{web-guid}'")
    name: str | None = None
    display_name: str | None = None
    web_url: str | None = None
    description: str | None = None
    created: str | None = None
    last_modified: str | None = None


class SiteDetail(SiteSummary):
    hostname: str | None = None
    is_root: bool = False
    is_personal_site: bool = False


class SitesPage(BaseModel):
    sites: list[SiteSummary]
    next_page_token: str | None = Field(
        default=None, description="Pass back as page_token to fetch the next page. Absent on the last page."
    )


class ListSummary(BaseModel):
    id: str
    name: str | None = None
    display_name: str | None = None
    description: str | None = None
    web_url: str | None = None
    template: str | None = Field(default=None, description="e.g. genericList, documentLibrary, events")
    is_document_library: bool = False
    hidden: bool = False
    created: str | None = None
    last_modified: str | None = None


class ListsPage(BaseModel):
    site_id: str
    lists: list[ListSummary]
    next_page_token: str | None = None


class ListItem(BaseModel):
    id: str
    web_url: str | None = None
    content_type: str | None = None
    created: str | None = None
    created_by: str | None = None
    last_modified: str | None = None
    last_modified_by: str | None = None
    etag: str | None = Field(
        default=None,
        description="Version tag of the item. Pass it to sharepoint_update_item / sharepoint_delete_item "
        "as etag; it changes on every update.",
    )
    fields: dict[str, Any] = Field(default_factory=dict, description="Column internal name -> value")


class ItemsPage(BaseModel):
    site_id: str
    list_id: str
    items: list[ListItem]
    next_page_token: str | None = None
