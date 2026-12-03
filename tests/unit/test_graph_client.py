import httpx
import pytest
import respx

from mcp_sharepoint.graph import (
    GraphAuthError,
    GraphClient,
    GraphError,
    InvalidInputError,
    MsalTokenProvider,
    NotFoundError,
    StaticTokenProvider,
)

pytestmark = pytest.mark.unit

BASE = "https://graph.microsoft.com/v1.0"


@pytest.fixture
async def client():
    c = GraphClient(StaticTokenProvider("tok-123"), base_url=BASE, max_retries=2, backoff_base=0)
    yield c
    await c.aclose()


@respx.mock
async def test_get_sends_bearer_token_and_returns_json(client):
    route = respx.get(f"{BASE}/sites/root").mock(return_value=httpx.Response(200, json={"id": "root"}))
    assert await client.get("sites/root") == {"id": "root"}
    assert route.calls.last.request.headers["Authorization"] == "Bearer tok-123"


@respx.mock
async def test_get_passes_query_params_and_extra_headers(client):
    route = respx.get(f"{BASE}/sites").mock(return_value=httpx.Response(200, json={"value": []}))
    await client.get("/sites", params={"search": "hr"}, headers={"Prefer": "x"})
    req = route.calls.last.request
    assert req.url.params["search"] == "hr"
    assert req.headers["Prefer"] == "x"


@respx.mock
async def test_retries_on_429_honouring_retry_after(client, monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(d):
        sleeps.append(d)

    monkeypatch.setattr("mcp_sharepoint.graph.client.anyio.sleep", fake_sleep)
    respx.get(f"{BASE}/sites/root").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    assert await client.get("sites/root") == {"ok": True}
    assert sleeps == [2.0]


@respx.mock
async def test_retry_after_is_capped(client, monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(d):
        sleeps.append(d)

    monkeypatch.setattr("mcp_sharepoint.graph.client.anyio.sleep", fake_sleep)
    respx.get(f"{BASE}/x").mock(
        side_effect=[httpx.Response(503, headers={"Retry-After": "9999"}), httpx.Response(200, json={})]
    )
    await client.get("x")
    assert sleeps == [30.0]


@respx.mock
async def test_gives_up_after_max_retries(client, monkeypatch):
    async def fake_sleep(d):
        return None

    monkeypatch.setattr("mcp_sharepoint.graph.client.anyio.sleep", fake_sleep)
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(503))
    with pytest.raises(GraphError) as exc:
        await client.get("x")
    assert exc.value.status == 503
    assert route.call_count == 3  # first try + 2 retries


@respx.mock
async def test_network_errors_are_retried_then_wrapped(client, monkeypatch):
    async def fake_sleep(d):
        return None

    monkeypatch.setattr("mcp_sharepoint.graph.client.anyio.sleep", fake_sleep)
    respx.get(f"{BASE}/x").mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(GraphError, match="Network error"):
        await client.get("x")


@respx.mock
async def test_404_maps_to_not_found_with_graph_message(client):
    respx.get(f"{BASE}/sites/nope").mock(
        return_value=httpx.Response(
            404,
            json={"error": {"code": "itemNotFound", "message": "Requested site could not be found"}},
            headers={"request-id": "rid-1"},
        )
    )
    with pytest.raises(NotFoundError) as exc:
        await client.get("sites/nope")
    assert exc.value.to_payload() == {
        "error": {
            "code": "itemNotFound",
            "message": "Requested site could not be found",
            "status": 404,
            "request_id": "rid-1",
        }
    }


@respx.mock
async def test_403_is_not_retried_and_keeps_graph_code(client):
    route = respx.get(f"{BASE}/x").mock(
        return_value=httpx.Response(403, json={"error": {"code": "accessDenied", "message": "Denied"}})
    )
    with pytest.raises(GraphError) as exc:
        await client.get("x")
    assert (exc.value.status, exc.value.code) == (403, "accessDenied")
    assert route.call_count == 1


@respx.mock
async def test_non_json_error_body(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(400, text="<html>bad</html>"))
    with pytest.raises(GraphError, match="HTTP 400"):
        await client.get("x")


@respx.mock
async def test_empty_success_body_returns_empty_dict(client):
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(204))
    assert await client.get("x") == {}


@respx.mock
async def test_absolute_next_link_on_graph_is_followed(client):
    respx.get(f"{BASE}/sites", params={"$skiptoken": "abc"}).mock(
        return_value=httpx.Response(200, json={"value": [1]})
    )
    assert await client.get(f"{BASE}/sites?$skiptoken=abc") == {"value": [1]}


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/v1.0/sites",
        "https://graph.microsoft.com.evil.com/v1.0/sites",
        "http://graph.microsoft.com/v1.0/sites",
        "https://graph.microsoft.com/beta/sites",
        "https://user@graph.microsoft.com/v1.0/sites",
        "https://graph.microsoft.com:8443/v1.0/sites",
        "https://graph.microsoft.com/v1.0/../beta/sites",
    ],
)
async def test_refuses_to_send_token_outside_graph(client, url):
    with pytest.raises(InvalidInputError):
        await client.get(url)


class _FakeMsalApp:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def acquire_token_for_client(self, scopes):
        self.calls += 1
        assert scopes == ["https://graph.microsoft.com/.default"]
        return self.result


async def test_msal_provider_returns_access_token():
    provider = MsalTokenProvider(
        tenant_id="t", client_id="c", client_secret="s", app=_FakeMsalApp({"access_token": "abc"})
    )
    assert await provider.get_token() == "abc"


async def test_msal_provider_raises_on_failure_without_leaking_secret():
    provider = MsalTokenProvider(
        tenant_id="t",
        client_id="c",
        client_secret="very-secret",
        app=_FakeMsalApp(
            {"error": "invalid_client", "error_description": "AADSTS7000215: bad secret\nTrace"}
        ),
    )
    with pytest.raises(GraphAuthError) as exc:
        await provider.get_token()
    assert "invalid_client" in str(exc.value)
    assert "very-secret" not in str(exc.value)
    assert "Trace" not in str(exc.value)


def test_msal_provider_construction_does_no_network_io():
    # Would raise if MSAL tried authority discovery for this nonsense tenant at construction.
    MsalTokenProvider(tenant_id="not-a-tenant", client_id="c", client_secret="s")


async def test_msal_provider_wraps_authority_failures(monkeypatch):
    def boom(**kwargs):
        raise ValueError("Unable to get authority configuration")

    monkeypatch.setattr("mcp_sharepoint.graph.auth.msal.ConfidentialClientApplication", boom)
    provider = MsalTokenProvider(tenant_id="t", client_id="c", client_secret="s")
    with pytest.raises(GraphAuthError, match="Could not initialise MSAL"):
        await provider.get_token()


@respx.mock
async def test_post_sends_json_body(client):
    route = respx.post(f"{BASE}/invitations").mock(return_value=httpx.Response(201, json={"id": "inv"}))
    assert await client.post("invitations", json={"a": 1}) == {"id": "inv"}
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer tok-123"
    assert req.read() == b'{"a":1}' or req.read() == b'{"a": 1}'


async def test_post_refuses_absolute_urls(client):
    with pytest.raises(InvalidInputError):
        await client.post("https://evil.example/x", json={})


@respx.mock
async def test_sharepoint_style_error_message_is_unwrapped():
    c = GraphClient(StaticTokenProvider(), base_url="https://t.sharepoint.com/sites/x/_api", max_retries=0)
    respx.post("https://t.sharepoint.com/sites/x/_api/web/x").mock(
        return_value=httpx.Response(
            403,
            json={"error": {"code": "-2147024891, Access denied", "message": {"lang": "en", "value": "No"}}},
        )
    )
    with pytest.raises(GraphError) as info:
        await c.post("web/x", json={})
    assert info.value.message == "No" and info.value.status == 403
    await c.aclose()


def test_token_provider_requires_exactly_one_credential():
    with pytest.raises(GraphAuthError):
        MsalTokenProvider(tenant_id="t", client_id="c")
    with pytest.raises(GraphAuthError):
        MsalTokenProvider(tenant_id="t", client_id="c", client_secret="s", certificate_pem="p")


def test_token_provider_passes_certificate_to_msal(monkeypatch):
    captured = {}

    class FakeApp:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def acquire_token_for_client(self, scopes):
            return {"access_token": "tok"}

    monkeypatch.setattr("mcp_sharepoint.graph.auth.msal.ConfidentialClientApplication", FakeApp)
    p = MsalTokenProvider(tenant_id="t", client_id="c", certificate_pem="PEM", scopes=["x/.default"])
    assert p._acquire() == {"access_token": "tok"}
    assert captured["client_credential"] == {"private_key": "PEM", "public_certificate": "PEM"}
