"""In-memory Shopify, Entra and SharePoint used by tests, the regression pack and local runs."""

from __future__ import annotations

from collections.abc import AsyncIterator

from ..registration.fakes import FakeDirectory, FakeSiteAccess
from .models import ShopifyCustomer
from .shopify import ShopifyError

__all__ = ["FakeCustomerSource", "FakeDirectory", "FakeSiteAccess", "sample_customers"]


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
