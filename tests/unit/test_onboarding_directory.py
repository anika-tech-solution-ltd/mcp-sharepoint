import json

import httpx
import pytest
import respx

from mcp_sharepoint.graph import GraphClient, GraphError, StaticTokenProvider
from mcp_sharepoint.onboarding.directory import GraphDirectory, SharePointSiteAccess
from mcp_sharepoint.onboarding.models import DirectoryUser

pytestmark = pytest.mark.unit

G = "https://graph.microsoft.com/v1.0"
SITE = "https://anikatech.sharepoint.com/sites/CourseCatalog"
GUEST = {"id": "g1", "userPrincipalName": "a_example.com#EXT#@anikatech.onmicrosoft.com", "userType": "Guest"}


@pytest.fixture
async def directory():
    graph = GraphClient(StaticTokenProvider(), base_url=G, max_retries=0)
    yield GraphDirectory(graph, send_invitation_email=True)
    await graph.aclose()


@respx.mock
async def test_find_user_by_email_escapes_and_uses_advanced_query(directory):
    route = respx.get(f"{G}/users").mock(return_value=httpx.Response(200, json={"value": [GUEST]}))
    user = await directory.find_user_by_email("O'Neil@Example.com")
    assert user.is_guest and user.id == "g1"
    req = route.calls.last.request
    assert "mail eq 'o''neil@example.com'" in req.url.params["$filter"]
    assert req.headers["ConsistencyLevel"] == "eventual"


@respx.mock
async def test_find_user_returns_none_and_rejects_ambiguous_matches(directory):
    respx.get(f"{G}/users").mock(
        side_effect=[
            httpx.Response(200, json={"value": []}),
            httpx.Response(200, json={"value": [GUEST, GUEST]}),
        ]
    )
    assert await directory.find_user_by_email("a@example.com") is None
    with pytest.raises(GraphError) as info:
        await directory.find_user_by_email("a@example.com")
    assert info.value.status == 409


@respx.mock
async def test_invite_guest_posts_invitation_and_reads_back_upn(directory):
    invite = respx.post(f"{G}/invitations").mock(
        return_value=httpx.Response(201, json={"invitedUser": {"id": "g1"}, "status": "PendingAcceptance"})
    )
    respx.get(f"{G}/users/g1").mock(return_value=httpx.Response(200, json=GUEST))
    user = await directory.invite_guest("a@example.com", "Asha Patel", SITE)
    assert user.user_principal_name.endswith("#EXT#@anikatech.onmicrosoft.com")
    body = json.loads(invite.calls.last.request.content)
    assert body == {
        "invitedUserEmailAddress": "a@example.com",
        "invitedUserDisplayName": "Asha Patel",
        "inviteRedirectUrl": SITE,
        "sendInvitationMessage": True,
    }


@respx.mock
async def test_invite_without_user_id_is_an_error(directory):
    respx.post(f"{G}/invitations").mock(return_value=httpx.Response(201, json={}))
    with pytest.raises(GraphError, match="did not include"):
        await directory.invite_guest("a@example.com", "A", SITE)


@respx.mock
async def test_add_visitor_posts_login_name_to_visitors_group():
    sp = GraphClient(StaticTokenProvider(), base_url=f"{SITE}/_api", max_retries=0)
    route = respx.post(f"{SITE}/_api/web/AssociatedVisitorGroup/users").mock(
        return_value=httpx.Response(201, json={"d": {"Id": 12}})
    )
    access = SharePointSiteAccess({SITE: sp})
    await access.add_visitor(SITE, DirectoryUser("g1", GUEST["userPrincipalName"], "Guest"))
    req = route.calls.last.request
    assert json.loads(req.content) == {
        "__metadata": {"type": "SP.User"},
        "LoginName": "i:0#.f|membership|a_example.com#EXT#@anikatech.onmicrosoft.com",
    }
    assert req.headers["Content-Type"] == "application/json;odata=verbose"
    await sp.aclose()


async def test_add_visitor_refuses_unconfigured_site():
    with pytest.raises(GraphError, match="No SharePoint client"):
        await SharePointSiteAccess({}).add_visitor(
            "https://x.sharepoint.com/sites/other", DirectoryUser("g", "u", "Guest")
        )
