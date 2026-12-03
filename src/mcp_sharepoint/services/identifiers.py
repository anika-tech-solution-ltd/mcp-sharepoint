"""Validation and translation of user-supplied SharePoint identifiers into Graph path segments.

Everything an LLM passes us is untrusted. These helpers make sure identifiers can only
ever address the intended Graph resource (no path traversal, no extra segments).
"""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

from ..graph.errors import InvalidInputError

_SITE_ID = re.compile(r"^[A-Za-z0-9.\-]+(,[0-9a-fA-F\-]{36}){0,2}$")
_ITEM_ID = re.compile(r"^[0-9]{1,10}$")
_HOSTNAME = re.compile(r"^[a-z0-9\-]+(\.[a-z0-9\-]+)*\.sharepoint\.(com|us|de|cn)$")
_MANAGED_PATHS = {"sites", "teams", "personal"}
_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,254}$")


def site_path(site: str) -> str:
    """Return the Graph path (without leading slash) for a site reference.

    Accepts:
      * ``root`` - the tenant root site
      * a Graph site id, e.g. ``contoso.sharepoint.com,<guid>,<guid>``
      * a SharePoint URL, e.g. ``https://contoso.sharepoint.com/sites/hr/SitePages/Home.aspx``
    """
    value = (site or "").strip()
    if not value:
        raise InvalidInputError("site is required")
    if value.lower() == "root":
        return "sites/root"
    if value.lower().startswith(("https://", "http://")):
        return _site_path_from_url(value)
    if not _SITE_ID.match(value):
        raise InvalidInputError(
            "site must be 'root', a Graph site id (hostname,guid,guid) "
            "or a https://<tenant>.sharepoint.com URL"
        )
    return f"sites/{quote(value, safe=',.-')}"


def _site_path_from_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not _HOSTNAME.match(host) or parts.username or parts.port:
        raise InvalidInputError("site URL must be https://<tenant>.sharepoint.com/...")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) >= 2 and segments[0].lower() in _MANAGED_PATHS:
        name = segments[1]
        if name in {".", ".."} or not re.match(r"^[A-Za-z0-9_\-.]+$", name):
            raise InvalidInputError("site URL contains an invalid site name")
        return f"sites/{host}:/{segments[0].lower()}/{quote(name, safe='')}"
    return f"sites/{host}"


def list_segment(list_ref: str) -> str:
    """A list id (GUID) or list display name, URL-encoded as a single path segment."""
    value = (list_ref or "").strip()
    if not value:
        raise InvalidInputError("list is required")
    if len(value) > 255 or any(c in value for c in "/\\?#") or value in {".", ".."}:
        raise InvalidInputError("list must be a list id (GUID) or list title without '/', '\\', '?' or '#'")
    return quote(value, safe="-")


def item_segment(item_id: str | int) -> str:
    value = str(item_id).strip()
    if not _ITEM_ID.match(value):
        raise InvalidInputError("item_id must be the numeric SharePoint list item id")
    return value


def field_names(fields: list[str] | None) -> list[str] | None:
    """Column internal names for $select. Rejects anything that could alter the OData query."""
    if not fields:
        return None
    bad = [f for f in fields if not _FIELD_NAME.match(f)]
    if bad:
        raise InvalidInputError(f"Invalid field name(s): {', '.join(bad)}")
    return fields
