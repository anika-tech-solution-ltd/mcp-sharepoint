import json

import httpx
import pytest
import respx

from mcp_sharepoint.onboarding.shopify import ShopifyClient, ShopifyError, parse_customer

pytestmark = pytest.mark.unit

SHOP = "anikatech.myshopify.com"
GQL = f"https://{SHOP}/admin/api/2026-10/graphql.json"
TOKEN_URL = f"https://{SHOP}/admin/oauth/access_token"


def node(n, **kw):
    return {
        "id": f"gid://shopify/Customer/{n}",
        "firstName": "A",
        "lastName": "B",
        "verifiedEmail": True,
        "tags": ["phone_verified"],
        "updatedAt": "2026-12-01T00:00:00Z",
        "defaultEmailAddress": {"emailAddress": f"u{n}@example.com"},
        "defaultPhoneNumber": {"phoneNumber": "+447700900000"},
        "phoneVerifiedFlag": None,
        **kw,
    }


def page(nodes, cursor=None):
    return {
        "data": {
            "customers": {"nodes": nodes, "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor}}
        }
    }


def client(**kw):
    defaults = dict(shop=SHOP, api_version="2026-10", client_id="cid", client_secret="sec", backoff_base=0)
    return ShopifyClient(**{**defaults, **kw})


@respx.mock
async def test_client_credentials_token_is_fetched_once_and_cached():
    token = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200, json={"access_token": "shp-tok", "scope": "read_customers", "expires_in": 86399}
        )
    )
    gql = respx.post(GQL).mock(return_value=httpx.Response(200, json=page([node(1)])))
    c = client()
    assert [x.id async for x in c.customers("q", limit=10)] == ["gid://shopify/Customer/1"]
    assert [x.id async for x in c.customers("q", limit=10)] == ["gid://shopify/Customer/1"]
    assert token.call_count == 1
    form = dict(httpx.QueryParams(token.calls.last.request.content.decode()))
    assert form == {"grant_type": "client_credentials", "client_id": "cid", "client_secret": "sec"}
    assert gql.calls.last.request.headers["X-Shopify-Access-Token"] == "shp-tok"
    await c.aclose()


@respx.mock
async def test_static_token_skips_token_endpoint():
    token = respx.post(TOKEN_URL)
    respx.post(GQL).mock(return_value=httpx.Response(200, json=page([])))
    c = client(client_id="", client_secret="", access_token="shpat_x")
    assert [x async for x in c.customers("q", limit=5)] == []
    assert token.call_count == 0


@respx.mock
async def test_token_failure_is_reported_without_secret():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "shop_not_permitted"}))
    with pytest.raises(ShopifyError) as info:
        await client().graphql("q", {})
    assert "shop_not_permitted" in str(info.value) and "sec" not in str(info.value).replace("seconds", "")


@respx.mock
async def test_pagination_follows_cursor_and_respects_limit():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))
    route = respx.post(GQL).mock(
        side_effect=[
            httpx.Response(200, json=page([node(1), node(2)], cursor="c1")),
            httpx.Response(200, json=page([node(3)], cursor="c2")),
        ]
    )
    ids = [x.id async for x in client().customers("tag:'x'", limit=3)]
    assert ids == [f"gid://shopify/Customer/{i}" for i in (1, 2, 3)]
    second = json.loads(route.calls[1].request.content)["variables"]
    assert second["after"] == "c1" and second["first"] == 1 and second["query"] == "tag:'x'"


@respx.mock
async def test_metafield_variables_follow_configuration():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))
    route = respx.post(GQL).mock(return_value=httpx.Response(200, json=page([])))
    [x async for x in client(phone_metafield="custom.phone_verified").customers("q", limit=1)]
    variables = json.loads(route.calls.last.request.content)["variables"]
    assert (variables["phoneNamespace"], variables["phoneKey"]) == ("custom", "phone_verified")


@respx.mock
async def test_throttling_is_retried(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr("mcp_sharepoint.onboarding.shopify.anyio.sleep", no_sleep)
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))
    respx.post(GQL).mock(
        side_effect=[
            httpx.Response(
                200, json={"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]}
            ),
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, json={"data": {"ok": 1}}),
        ]
    )
    assert await client().graphql("q", {}) == {"ok": 1}


@respx.mock
async def test_graphql_errors_and_user_errors_raise():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))
    respx.post(GQL).mock(
        side_effect=[
            httpx.Response(200, json={"errors": [{"message": "Access denied for customers field."}]}),
            httpx.Response(
                200, json={"data": {"tagsAdd": {"node": None, "userErrors": [{"message": "nope"}]}}}
            ),
            httpx.Response(401, json={}),
        ]
    )
    c = client(max_retries=0)
    with pytest.raises(ShopifyError, match="Access denied"):
        await c.graphql("q", {})
    with pytest.raises(ShopifyError, match="nope"):
        await c.add_tags("gid://shopify/Customer/1", ["x"])
    with pytest.raises(ShopifyError, match="401"):
        await c.graphql("q", {})


def test_parse_customer_handles_missing_contact_points():
    c = parse_customer(
        {"id": "gid://shopify/Customer/9", "defaultEmailAddress": None, "defaultPhoneNumber": None}
    )
    assert (c.email, c.phone, c.email_verified, c.tags) == (None, None, False, ())
    assert parse_customer(node(1, phoneVerifiedFlag={"value": "true"})).phone_flag == "true"
