"""Entra ID guest accounts and SharePoint site access, using the registration (write) app.

Permissions the registration app needs (application permissions, admin consented):

* Microsoft Graph ``User.Invite.All``: create guest invitations
* Microsoft Graph ``User.Read.All``: find an existing user by email (keeps calls idempotent)
* SharePoint ``Sites.Selected`` + a ``fullcontrol`` grant on each managed site only, to change
  its Visitors group (Graph cannot change SharePoint group membership)
* Directory role *Guest Inviter* (works even when guest invitations are limited to admins)

See scripts/entra/register-write-app.ps1.
"""

from __future__ import annotations

import logging
from typing import Protocol

from ..graph import GraphClient, GraphError, NotFoundError
from .models import DirectoryUser

logger = logging.getLogger(__name__)

_USER_FIELDS = "id,userPrincipalName,userType,mail,externalUserState,accountEnabled,createdDateTime"
_VERBOSE = {
    "Accept": "application/json;odata=verbose",
    "Content-Type": "application/json;odata=verbose",
}


class Directory(Protocol):
    async def find_user_by_email(self, email: str) -> DirectoryUser | None: ...

    async def invite_guest(self, email: str, display_name: str, redirect_url: str) -> DirectoryUser: ...


class SiteAccess(Protocol):
    async def add_visitor(self, site_url: str, user: DirectoryUser) -> None: ...

    async def remove_visitor(self, site_url: str, user: DirectoryUser) -> None: ...

    async def is_visitor(self, site_url: str, user: DirectoryUser) -> bool: ...


def _odata_literal(value: str) -> str:
    return value.replace("'", "''")


def _user(body: dict) -> DirectoryUser:
    return DirectoryUser(
        id=body["id"],
        user_principal_name=body.get("userPrincipalName") or "",
        user_type=body.get("userType") or "",
        mail=body.get("mail"),
        invitation_state=body.get("externalUserState"),
        account_enabled=body.get("accountEnabled"),
        created=body.get("createdDateTime"),
    )


def login_name(user: DirectoryUser) -> str:
    return f"i:0#.f|membership|{user.user_principal_name}"


class GraphDirectory:
    def __init__(self, graph: GraphClient, *, send_invitation_email: bool = True) -> None:
        self._graph = graph
        self.send_invitation_email = send_invitation_email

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
                "sendInvitationMessage": self.send_invitation_email,
            },
        )
        invited_id = (body.get("invitedUser") or {}).get("id")
        if not invited_id:
            raise GraphError("Invitation response did not include the guest's id", code="invalidResponse")
        # The invitation response omits the UPN SharePoint needs; read the new account back.
        return _user(await self._graph.get(f"users/{invited_id}", params={"$select": _USER_FIELDS}))


class SharePointSiteAccess:
    """Read access = membership of the site's Visitors group, via SharePoint REST.

    ``clients`` maps a site URL to a client whose base URL is ``<site>/_api`` and whose token
    is for ``https://<tenant>.sharepoint.com/.default`` (certificate-based app-only).
    """

    def __init__(self, clients: dict[str, GraphClient]) -> None:
        self._clients = {url.rstrip("/").lower(): c for url, c in clients.items()}

    def _client(self, site_url: str) -> GraphClient:
        client = self._clients.get(site_url.rstrip("/").lower())
        if client is None:
            raise GraphError(f"No SharePoint client configured for {site_url}", code="siteNotConfigured")
        return client

    @staticmethod
    def _login_param(user: DirectoryUser) -> dict[str, str]:
        return {"@v": f"'{_odata_literal(login_name(user))}'"}

    async def add_visitor(self, site_url: str, user: DirectoryUser) -> None:
        # Adding someone already in the group is a no-op, so this is safe to repeat.
        await self._client(site_url).post(
            "web/AssociatedVisitorGroup/users",
            json={"__metadata": {"type": "SP.User"}, "LoginName": login_name(user)},
            headers=_VERBOSE,
        )

    async def remove_visitor(self, site_url: str, user: DirectoryUser) -> None:
        await self._client(site_url).post(
            "web/AssociatedVisitorGroup/users/removeByLoginName(@v)",
            json=None,
            params=self._login_param(user),
            headers=_VERBOSE,
        )

    async def visitor_group(self, site_url: str) -> str:
        """Title of the site's Visitors group (a read-only probe of the app's site access)."""
        body = await self._client(site_url).get(
            "web/AssociatedVisitorGroup", params={"$select": "Title"}, headers=_VERBOSE
        )
        return str((body.get("d") or body).get("Title") or "")

    async def is_visitor(self, site_url: str, user: DirectoryUser) -> bool:
        try:
            await self._client(site_url).get(
                "web/AssociatedVisitorGroup/users/getByLoginName(@v)",
                params=self._login_param(user),
                headers=_VERBOSE,
            )
        except NotFoundError:
            return False
        except GraphError as exc:
            # Some SharePoint versions report a missing user as an error other than 404.
            if "cannot be found" in exc.message.lower():
                return False
            raise
        return True
