"""In-memory SharePoint backend with realistic sample data.

Used for local development, the test console and the regression pack, so the full MCP
stack can be exercised without a Microsoft 365 tenant. Refused in production by config.
Its behaviour (validation, pagination, errors) mirrors the Graph backend on purpose.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from ..graph.errors import InvalidInputError, NotFoundError
from ..models import ItemsPage, ListItem, ListsPage, ListSummary, SiteDetail, SitesPage, SiteSummary
from .identifiers import field_names, item_segment, list_segment, site_path

HOST = "contoso.sharepoint.com"
_TS = "2026-11-01T09:00:00Z"

ROOT_ID = f"{HOST},11111111-1111-1111-1111-111111111111,aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
HR_ID = f"{HOST},22222222-2222-2222-2222-222222222222,bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
PROJECTS_ID = f"{HOST},33333333-3333-3333-3333-333333333333,cccccccc-cccc-cccc-cccc-cccccccccccc"


def _site(site_id: str, name: str, display: str, path: str, desc: str) -> dict[str, Any]:
    return {
        "id": site_id,
        "name": name,
        "display_name": display,
        "web_url": f"https://{HOST}{path}",
        "description": desc,
        "created": "2025-01-15T10:00:00Z",
        "last_modified": _TS,
        "path": path,
    }


def _list(list_id: str, name: str, display: str, site_url: str, template: str, hidden: bool = False):
    return {
        "id": list_id,
        "name": name,
        "display_name": display,
        "description": f"{display} ({template})",
        "web_url": f"{site_url}/Lists/{name}",
        "template": template,
        "is_document_library": template == "documentLibrary",
        "hidden": hidden,
        "created": "2025-02-01T10:00:00Z",
        "last_modified": _TS,
    }


def _build_dataset() -> dict[str, Any]:
    sites = [
        _site(ROOT_ID, "root", "Contoso Intranet", "", "Company home page"),
        _site(HR_ID, "hr", "Human Resources", "/sites/hr", "Policies, onboarding and people news"),
        _site(
            PROJECTS_ID, "projects", "Projects Hub", "/sites/projects", "Delivery tracking for client work"
        ),
    ]
    hr_url = f"https://{HOST}/sites/hr"
    proj_url = f"https://{HOST}/sites/projects"
    lists = {
        ROOT_ID: [
            _list(
                "10000000-0000-0000-0000-000000000001",
                "Announcements",
                "Announcements",
                f"https://{HOST}",
                "announcements",
            ),
            _list(
                "10000000-0000-0000-0000-000000000002",
                "Shared Documents",
                "Documents",
                f"https://{HOST}",
                "documentLibrary",
            ),
        ],
        HR_ID: [
            _list("20000000-0000-0000-0000-000000000001", "Policies", "Policies", hr_url, "genericList"),
            _list(
                "20000000-0000-0000-0000-000000000002",
                "Shared Documents",
                "Documents",
                hr_url,
                "documentLibrary",
            ),
            _list(
                "20000000-0000-0000-0000-000000000003",
                "Workflow Tasks",
                "Workflow Tasks",
                hr_url,
                "tasks",
                hidden=True,
            ),
        ],
        PROJECTS_ID: [
            _list("30000000-0000-0000-0000-000000000001", "Projects", "Projects", proj_url, "genericList"),
            _list("30000000-0000-0000-0000-000000000002", "Risks", "Risks", proj_url, "genericList"),
        ],
    }
    policies = [
        ("Annual Leave Policy", "Leave", "Published", 3),
        ("Remote Working Policy", "Working Arrangements", "Published", 2),
        ("Expenses Policy", "Finance", "Draft", 1),
        ("Code of Conduct", "Conduct", "Published", 5),
        ("Parental Leave Policy", "Leave", "Published", 2),
    ]
    projects = [
        ("SharePoint Migration - Fabrikam", "Active", "Arvind Gupta", 120000),
        ("Copilot Readiness - Northwind", "Active", "Jane Smith", 45000),
        ("Intranet Refresh - Contoso", "Closed", "Arvind Gupta", 80000),
        ("Records Management - Tailspin", "Pipeline", "Sam Lee", 60000),
    ]
    items: dict[tuple[str, str], list[dict[str, Any]]] = {
        (HR_ID, "20000000-0000-0000-0000-000000000001"): [
            _item(
                i + 1,
                f"{hr_url}/Lists/Policies/DispForm.aspx?ID={i + 1}",
                {"Title": t, "Category": c, "Status": s, "Version": v},
            )
            for i, (t, c, s, v) in enumerate(policies)
        ],
        (PROJECTS_ID, "30000000-0000-0000-0000-000000000001"): [
            _item(
                i + 1,
                f"{proj_url}/Lists/Projects/DispForm.aspx?ID={i + 1}",
                {"Title": t, "Status": s, "ProjectManager": pm, "Budget": b},
            )
            for i, (t, s, pm, b) in enumerate(projects)
        ],
        (PROJECTS_ID, "30000000-0000-0000-0000-000000000002"): [
            _item(
                1,
                f"{proj_url}/Lists/Risks/DispForm.aspx?ID=1",
                {"Title": "Throttling during bulk copy", "Severity": "High", "Status": "Open"},
            ),
        ],
    }
    return {"sites": sites, "lists": lists, "items": items}


def _item(item_id: int, url: str, fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item_id),
        "web_url": url,
        "content_type": "Item",
        "created": "2026-03-01T09:00:00Z",
        "created_by": "admin@contoso.onmicrosoft.com",
        "last_modified": _TS,
        "last_modified_by": "admin@contoso.onmicrosoft.com",
        "fields": {"id": str(item_id), **fields},
    }


_EQ_FILTER = re.compile(r"^\s*fields/(\w+)\s+eq\s+(?:'([^']*)'|(-?\d+(?:\.\d+)?))\s*$")


class FakeSharePointService:
    def __init__(self) -> None:
        self._data = _build_dataset()

    async def aclose(self) -> None:
        return None

    # -- helpers -------------------------------------------------------------------------
    @staticmethod
    def _paginate(
        rows: list[Any], top: int, page_token: str | None, kind: str
    ) -> tuple[list[Any], str | None]:
        offset = 0
        if page_token:
            prefix = f"fake:{kind}:"
            if not page_token.startswith(prefix) or not page_token[len(prefix) :].isdigit():
                raise InvalidInputError("Invalid page_token: pass back the value from the previous page")
            offset = int(page_token[len(prefix) :])
        page = rows[offset : offset + top]
        nxt = f"fake:{kind}:{offset + top}" if offset + top < len(rows) else None
        return page, nxt

    def _resolve_site(self, site: str) -> dict[str, Any]:
        path = site_path(site)  # same validation as the Graph backend
        for s in self._data["sites"]:
            if path == "sites/root" and s["id"] == ROOT_ID:
                return s
            if path == f"sites/{s['id']}":
                return s
            if ":" in path and path.lower() == f"sites/{HOST}:{s['path']}".lower():
                return s
            if path == f"sites/{HOST}" and s["id"] == ROOT_ID:
                return s
        raise NotFoundError("Requested site could not be found")

    def _resolve_list(self, site_id: str, list_ref: str) -> dict[str, Any]:
        list_segment(list_ref)
        for lst in self._data["lists"].get(site_id, []):
            if list_ref.lower() in {lst["id"].lower(), lst["display_name"].lower(), lst["name"].lower()}:
                return lst
        raise NotFoundError(f"List '{list_ref}' does not exist at site with URL")

    # -- service API ---------------------------------------------------------------------
    async def list_sites(self, search: str, top: int, page_token: str | None) -> SitesPage:
        term = (search or "*").strip().lower()
        rows = [
            s
            for s in self._data["sites"]
            if term in {"", "*"} or term in s["display_name"].lower() or term in s["name"].lower()
        ]
        page, nxt = self._paginate(rows, top, page_token, "sites")
        fields = SiteSummary.model_fields
        return SitesPage(
            sites=[SiteSummary(**{k: v for k, v in s.items() if k in fields}) for s in page],
            next_page_token=nxt,
        )

    async def get_site(self, site: str) -> SiteDetail:
        s = self._resolve_site(site)
        fields = SiteSummary.model_fields
        return SiteDetail(
            **{k: v for k, v in s.items() if k in fields},
            hostname=HOST,
            is_root=s["id"] == ROOT_ID,
        )

    async def list_lists(
        self, site: str, include_hidden: bool, top: int, page_token: str | None
    ) -> ListsPage:
        s = self._resolve_site(site)
        rows = [lst for lst in self._data["lists"].get(s["id"], []) if include_hidden or not lst["hidden"]]
        page, nxt = self._paginate(rows, top, page_token, "lists")
        return ListsPage(site_id=s["id"], lists=[ListSummary(**lst) for lst in page], next_page_token=nxt)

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
        s = self._resolve_site(site)
        lst = self._resolve_list(s["id"], list_ref)
        fields = field_names(fields)
        rows = copy.deepcopy(self._data["items"].get((s["id"], lst["id"]), []))
        if filter:
            m = _EQ_FILTER.match(filter)
            if not m:
                raise InvalidInputError(
                    "The fake backend supports only filters of the form: fields/<Name> eq 'value'"
                )
            name, text, number = m.groups()
            expected: Any = text if text is not None else float(number)
            rows = [r for r in rows if r["fields"].get(name) == expected]
        if order_by:
            name, _, direction = order_by.replace("fields/", "").partition(" ")
            rows.sort(
                key=lambda r: (r["fields"].get(name) is None, r["fields"].get(name)),
                reverse=direction.strip().lower() == "desc",
            )
        if fields:
            for r in rows:
                r["fields"] = {k: v for k, v in r["fields"].items() if k in fields or k == "id"}
        page, nxt = self._paginate(rows, top, page_token, "items")
        return ItemsPage(
            site_id=s["id"], list_id=list_ref, items=[ListItem(**r) for r in page], next_page_token=nxt
        )

    async def get_item(self, site: str, list_ref: str, item_id: str) -> ListItem:
        s = self._resolve_site(site)
        lst = self._resolve_list(s["id"], list_ref)
        wanted = item_segment(item_id)
        for r in self._data["items"].get((s["id"], lst["id"]), []):
            if r["id"] == wanted:
                return ListItem(**copy.deepcopy(r))
        raise NotFoundError("The specified list item was not found")
