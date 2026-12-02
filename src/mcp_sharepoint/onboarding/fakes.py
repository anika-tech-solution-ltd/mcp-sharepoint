"""In-memory Shopify, Entra and SharePoint used by tests, the regression pack and local runs."""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator

from ..graph import GraphError
from .models import DirectoryUser, ShopifyCustomer
from .shopify import ShopifyError


class FakeCustomerSource:
    def __init__(self, customers: list[ShopifyCustomer] | None = None) -> None:
        self.customers_by_id = {c.id: c for c in customers or sample_customers()}
        self.tag_calls: list[tuple[str, list[str]]] = []
        self.fail_tagging = False
        self.queries: list[str] = []

    async def customers(self, query: str, *, limit: int) -> AsyncIterator[ShopifyCustomer]:
        # The fake ignores the search string (evaluate() is the source of truth) but records it.
        self.queries.append(query)
        for customer in list(self.customers_by_id.values())[:limit]:
            yield customer

    async def add_tags(self, customer_id: str, tags: list[str]) -> None:
        if self.fail_tagging:
            raise ShopifyError("simulated Shopify outage", status=503)
        self.tag_calls.append((customer_id, tags))
        c = self.customers_by_id[customer_id]
        merged = tuple(dict.fromkeys([*c.tags, *tags]))
        self.customers_by_id[customer_id] = ShopifyCustomer(**{**c.__dict__, "tags": merged})

    async def aclose(self) -> None:
        return None


class FakeDirectory:
    """Guests keyed by email. Seed members to simulate staff accounts."""

    TENANT = "anikatech.onmicrosoft.com"

    def __init__(self, members: dict[str, DirectoryUser] | None = None) -> None:
        self.users: dict[str, DirectoryUser] = dict(members or {})
        self.invitations: list[str] = []
        self.reject_emails: set[str] = set()  # Entra answers 400 for these
        self.unavailable = False  # simulate a Graph outage (503)
        self._ids = itertools.count(1)

    async def find_user_by_email(self, email: str) -> DirectoryUser | None:
        if self.unavailable:
            raise GraphError("Service unavailable", status=503, code="serviceNotAvailable")
        return self.users.get(email.lower())

    async def invite_guest(self, email: str, display_name: str, redirect_url: str) -> DirectoryUser:
        if self.unavailable:
            raise GraphError("Service unavailable", status=503, code="serviceNotAvailable")
        if email in self.reject_emails:
            raise GraphError("The invited user email address is invalid.", status=400, code="BadRequest")
        self.invitations.append(email)
        upn = f"{email.replace('@', '_')}#EXT#@{self.TENANT}"
        user = DirectoryUser(
            id=f"guest-{next(self._ids)}", user_principal_name=upn, user_type="Guest", mail=email
        )
        self.users[email.lower()] = user
        return user


class FakeSiteAccess:
    def __init__(self) -> None:
        self.visitors: dict[str, set[str]] = {}
        self.fail_next = 0  # number of upcoming calls that fail with 503

    async def add_visitor(self, site_url: str, user: DirectoryUser) -> None:
        if self.fail_next:
            self.fail_next -= 1
            raise GraphError("SharePoint is busy", status=503, code="serverBusy")
        self.visitors.setdefault(site_url, set()).add(user.user_principal_name)


def sample_customers() -> list[ShopifyCustomer]:
    """A small, varied set of registrations for local runs and the test console."""
    return [
        ShopifyCustomer(
            "gid://shopify/Customer/1001",
            "asha.patel@example.com",
            True,
            "+447700900001",
            "Asha",
            "Patel",
            ("phone_verified",),
        ),
        ShopifyCustomer(
            "gid://shopify/Customer/1002",
            "ben.okoro@example.org",
            True,
            "+447700900002",
            "Ben",
            "Okoro",
            ("phone_verified", "newsletter"),
        ),
        ShopifyCustomer(
            "gid://shopify/Customer/1003",
            "chen.li@example.net",
            False,
            "+447700900003",
            "Chen",
            "Li",
            ("phone_verified",),
        ),
        ShopifyCustomer(
            "gid://shopify/Customer/1004",
            "dana.smith@example.com",
            True,
            "+447700900004",
            "Dana",
            "Smith",
        ),
        ShopifyCustomer(
            "gid://shopify/Customer/1005",
            "eve.jones@example.com",
            True,
            None,
            "Eve",
            "Jones",
            ("phone_verified",),
        ),
    ]
