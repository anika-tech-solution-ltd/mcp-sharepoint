import json

import httpx
import pytest
import respx

from mcp_sharepoint.graph import GraphClient, GraphError, StaticTokenProvider
from mcp_sharepoint.registration.directory import GraphDirectory, SharePointSiteAccess
from mcp_sharepoint.registration.models import DirectoryUser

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


@respx.mock
async def test_is_visitor_and_remove_use_encoded_login_name():
    sp = GraphClient(StaticTokenProvider(), base_url=f"{SITE}/_api", max_retries=0)
    access = SharePointSiteAccess({SITE.upper(): sp})  # lookup is case-insensitive
    user = DirectoryUser("g1", "o'neil_example.com#EXT#@t.onmicrosoft.com", "Guest")
    get = respx.get(f"{SITE}/_api/web/AssociatedVisitorGroup/users/getByLoginName(@v)").mock(
        side_effect=[
            httpx.Response(200, json={"d": {"Id": 7}}),
            httpx.Response(
                404, json={"error": {"code": "-2146232832", "message": {"value": "User cannot be found."}}}
            ),
            httpx.Response(500, json={"error": {"code": "x", "message": {"value": "User cannot be found."}}}),
            httpx.Response(403, json={"error": {"code": "x", "message": {"value": "Access denied."}}}),
        ]
    )
    assert await access.is_visitor(SITE, user) is True
    assert (
        get.calls.last.request.url.params["@v"]
        == "'i:0#.f|membership|o''neil_example.com#EXT#@t.onmicrosoft.com'"
    )
    assert await access.is_visitor(SITE, user) is False
    assert await access.is_visitor(SITE, user) is False
    with pytest.raises(GraphError):
        await access.is_visitor(SITE, user)

    remove = respx.post(f"{SITE}/_api/web/AssociatedVisitorGroup/users/removeByLoginName(@v)").mock(
        return_value=httpx.Response(200, json={})
    )
    await access.remove_visitor(SITE, user)
    assert remove.calls.last.request.url.params["@v"].startswith("'i:0#.f|membership|o''neil")
    await sp.aclose()


@respx.mock
async def test_directory_user_carries_invitation_state(directory):
    respx.get(f"{G}/users").mock(
        return_value=httpx.Response(
            200, json={"value": [{**GUEST, "externalUserState": "Accepted", "accountEnabled": True}]}
        )
    )
    user = await directory.find_user_by_email("a@example.com")
    assert (user.invitation_state, user.account_enabled) == ("Accepted", True)


@respx.mock
async def test_visitor_group_probe():
    sp = GraphClient(StaticTokenProvider(), base_url=f"{SITE}/_api", max_retries=0)
    respx.get(f"{SITE}/_api/web/AssociatedVisitorGroup").mock(
        return_value=httpx.Response(200, json={"d": {"Title": "CourseCatalog Visitors"}})
    )
    assert await SharePointSiteAccess({SITE: sp}).visitor_group(SITE) == "CourseCatalog Visitors"
    await sp.aclose()
