"""Entra ID guest accounts and SharePoint site access for the onboarding worker.

Permissions the onboarding app needs (application permissions, admin consented):

* Microsoft Graph ``User.Invite.All``: create guest invitations
* Microsoft Graph ``User.Read.All``: find an existing guest by email (keeps re-runs idempotent)
* SharePoint ``Sites.Selected`` + a ``fullcontrol`` grant on the catalog site only, to add
  people to the site's Visitors group (Graph cannot change SharePoint group membership).
"""

from __future__ import annotations

import logging
from typing import Protocol

from ..graph import GraphClient, GraphError
from .models import DirectoryUser

logger = logging.getLogger(__name__)

_USER_FIELDS = "id,userPrincipalName,userType,mail"


class Directory(Protocol):
    async def find_user_by_email(self, email: str) -> DirectoryUser | None: ...

    async def invite_guest(self, email: str, display_name: str, redirect_url: str) -> DirectoryUser: ...


class SiteAccess(Protocol):
    async def add_visitor(self, site_url: str, user: DirectoryUser) -> None: ...


def _odata_literal(value: str) -> str:
    return value.replace("'", "''")


def _user(body: dict) -> DirectoryUser:
    return DirectoryUser(
        id=body["id"],
        user_principal_name=body.get("userPrincipalName") or "",
        user_type=body.get("userType") or "",
        mail=body.get("mail"),
    )


class GraphDirectory:
    def __init__(self, graph: GraphClient, *, send_invitation_email: bool = True) -> None:
        self._graph = graph
        self._send_email = send_invitation_email

    async def find_user_by_email(self, email: str) -> DirectoryUser | None:
        literal = _odata_literal(email.lower())
        body = await self._graph.get(
            "users",
            params={
                "$filter": f"mail eq '{literal}' or otherMails/any(m:m eq '{literal}')",
                "$select": _USER_FIELDS,
                "$count": "true",
            },
            headers={"ConsistencyLevel": "eventual"},
        )
        users = [_user(u) for u in body.get("value") or []]
        if len(users) > 1:
            # Ambiguous: never pick one at random; a human must resolve duplicates.
            raise GraphError(
                f"{len(users)} directory users match this email", code="ambiguousUser", status=409
            )
        return users[0] if users else None

    async def invite_guest(self, email: str, display_name: str, redirect_url: str) -> DirectoryUser:
        body = await self._graph.post(
            "invitations",
            json={
                "invitedUserEmailAddress": email,
                "invitedUserDisplayName": display_name,
                "inviteRedirectUrl": redirect_url,
                "sendInvitationMessage": self._send_email,
            },
        )
        invited_id = (body.get("invitedUser") or {}).get("id")
        if not invited_id:
            raise GraphError("Invitation response did not include the guest's id", code="invalidResponse")
        # The invitation response omits the UPN SharePoint needs; read the new account back.
        return _user(await self._graph.get(f"users/{invited_id}", params={"$select": _USER_FIELDS}))


class SharePointSiteAccess:
    """Adds users to a site's Visitors (read) group through SharePoint REST.

    ``clients`` maps a site URL to a client whose base URL is ``<site>/_api`` and whose token
    is for ``https://<tenant>.sharepoint.com/.default`` (certificate-based app-only).
    """

    def __init__(self, clients: dict[str, GraphClient]) -> None:
        self._clients = clients

    async def add_visitor(self, site_url: str, user: DirectoryUser) -> None:
        client = self._clients.get(site_url)
        if client is None:
            raise GraphError(f"No SharePoint client configured for {site_url}", code="siteNotConfigured")
        login = f"i:0#.f|membership|{user.user_principal_name}"
        # Adding someone already in the group is a no-op, so this is safe to repeat.
        await client.post(
            "web/AssociatedVisitorGroup/users",
            json={"__metadata": {"type": "SP.User"}, "LoginName": login},
            headers={
                "Accept": "application/json;odata=verbose",
                "Content-Type": "application/json;odata=verbose",
            },
        )
