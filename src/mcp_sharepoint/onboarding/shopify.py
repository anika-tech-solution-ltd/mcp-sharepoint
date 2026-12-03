"""Shopify Admin GraphQL client for the onboarding worker.

Authentication (https://shopify.dev/docs/apps/build/authentication-authorization/access-tokens):

* Dev Dashboard app installed on our own store: the client credentials grant exchanges the
  app's client id + secret for a 24-hour token. Tokens are cached and renewed before expiry.
* An existing admin-created custom app: a fixed ``shpat_`` token.

Required access scopes: ``read_customers`` (poll) and ``write_customers`` (tag customers as
onboarded / failed). The app also needs protected customer data access for name, email and phone.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from typing import Any, Protocol

import anyio
import httpx

from .models import ShopifyCustomer

logger = logging.getLogger(__name__)

CUSTOMER_FIELDS = """
fragment OnboardingCustomerFields on Customer {
  id
  firstName
  lastName
  verifiedEmail
  tags
  updatedAt
  defaultEmailAddress { emailAddress }
  defaultPhoneNumber { phoneNumber }
  phoneVerifiedFlag: metafield(namespace: $phoneNamespace, key: $phoneKey) { value }
}
"""

CUSTOMERS_QUERY = (
    CUSTOMER_FIELDS
    + """
query OnboardingCustomers(
  $first: Int!, $after: String, $query: String, $phoneNamespace: String!, $phoneKey: String!
) {
  customers(first: $first, after: $after, query: $query, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes { ...OnboardingCustomerFields }
  }
}
"""
)

TAGS_ADD_MUTATION = """
mutation OnboardingTagCustomer($id: ID!, $tags: [String!]!) {
  tagsAdd(id: $id, tags: $tags) {
    node { id }
    userErrors { field message }
  }
}
"""

# Used when no metafield is configured: the alias then resolves to null for every customer.
_UNUSED_METAFIELD = ("onboarding", "unused")
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class ShopifyError(Exception):
    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class CustomerSource(Protocol):
    def customers(self, query: str, *, limit: int) -> AsyncIterator[ShopifyCustomer]: ...

    async def add_tags(self, customer_id: str, tags: list[str]) -> None: ...

    async def aclose(self) -> None: ...


def parse_customer(node: dict[str, Any]) -> ShopifyCustomer:
    email = (node.get("defaultEmailAddress") or {}).get("emailAddress")
    phone = (node.get("defaultPhoneNumber") or {}).get("phoneNumber")
    flag = (node.get("phoneVerifiedFlag") or {}).get("value")
    return ShopifyCustomer(
        id=node["id"],
        email=email,
        email_verified=bool(node.get("verifiedEmail")),
        phone=phone,
        first_name=node.get("firstName") or "",
        last_name=node.get("lastName") or "",
        tags=tuple(node.get("tags") or ()),
        phone_flag=flag,
        updated_at=node.get("updatedAt") or "",
    )


class ShopifyClient:
    def __init__(
        self,
        *,
        shop: str,
        api_version: str,
        client_id: str = "",
        client_secret: str = "",
        access_token: str = "",
        phone_metafield: str = "",
        http_client: httpx.AsyncClient | None = None,
        max_retries: int = 3,
        backoff_base: float = 1.0,
    ) -> None:
        self._shop = shop
        self._endpoint = f"https://{shop}/admin/api/{api_version}/graphql.json"
        self._client_id = client_id
        self._client_secret = client_secret
        self._token = access_token
        self._token_expires = float("inf") if access_token else 0.0
        self._metafield = tuple(phone_metafield.split(".", 1)) if phone_metafield else _UNUSED_METAFIELD
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=30.0)
        self._max_retries = max_retries
        self._backoff_base = backoff_base

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def _access_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires:
            return self._token
        response = await self._http.post(
            f"https://{self._shop}/admin/oauth/access_token",
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
        )
        if not response.is_success:
            # The body can name the problem (e.g. shop_not_permitted) but never echoes the secret.
            raise ShopifyError(
                f"Shopify token request failed (HTTP {response.status_code}): {response.text[:200]}",
                status=response.status_code,
            )
        body = response.json()
        self._token = body["access_token"]
        self._token_expires = time.monotonic() + max(int(body.get("expires_in", 86399)) - 300, 60)
        logger.info("Shopify access token obtained", extra={"shopify_scopes": body.get("scope", "")})
        return self._token

    async def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        attempt = 0
        while True:
            token = await self._access_token()
            try:
                response = await self._http.post(
                    self._endpoint,
                    json={"query": query, "variables": variables},
                    headers={"X-Shopify-Access-Token": token},
                )
            except httpx.TransportError as exc:
                if attempt < self._max_retries:
                    attempt += 1
                    await anyio.sleep(self._backoff_base * 2 ** (attempt - 1))
                    continue
                raise ShopifyError(f"Network error calling Shopify: {exc.__class__.__name__}") from exc

            body = response.json() if response.content else {}
            throttled = any(
                (e.get("extensions") or {}).get("code") == "THROTTLED" for e in body.get("errors") or []
            )
            if (response.status_code in RETRYABLE_STATUS or throttled) and attempt < self._max_retries:
                attempt += 1
                delay = float(response.headers.get("Retry-After") or self._backoff_base * 2 ** (attempt - 1))
                logger.warning("Shopify throttled/unavailable; retry %d in %.1fs", attempt, delay)
                await anyio.sleep(min(delay, 30.0))
                continue
            if response.status_code == 401:
                self._token_expires = 0.0  # force a new token next time
            if not response.is_success:
                status = response.status_code
                raise ShopifyError(f"Shopify returned HTTP {status}", status=status)
            if body.get("errors"):
                messages = "; ".join(str(e.get("message")) for e in body["errors"])
                raise ShopifyError(f"Shopify GraphQL error: {messages}")
            return body.get("data") or {}

    async def customers(self, query: str, *, limit: int) -> AsyncIterator[ShopifyCustomer]:
        after: str | None = None
        seen = 0
        while seen < limit:
            data = await self.graphql(
                CUSTOMERS_QUERY,
                {
                    "first": min(100, limit - seen),
                    "after": after,
                    "query": query,
                    "phoneNamespace": self._metafield[0],
                    "phoneKey": self._metafield[1],
                },
            )
            page = data.get("customers") or {}
            for node in page.get("nodes") or []:
                seen += 1
                yield parse_customer(node)
            info = page.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                return
            after = info.get("endCursor")

    async def add_tags(self, customer_id: str, tags: list[str]) -> None:
        data = await self.graphql(TAGS_ADD_MUTATION, {"id": customer_id, "tags": tags})
        errors = (data.get("tagsAdd") or {}).get("userErrors") or []
        if errors:
            raise ShopifyError("tagsAdd failed: " + "; ".join(e.get("message", "") for e in errors))
