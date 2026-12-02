"""In-memory Entra directory and SharePoint site access for tests, the regression pack and local runs."""

from __future__ import annotations

import itertools

from ..graph import GraphError
from .models import DirectoryUser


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
            id=f"guest-{next(self._ids)}",
            user_principal_name=upn,
            user_type="Guest",
            mail=email,
            invitation_state="PendingAcceptance",
            account_enabled=True,
            created="2026-12-02T09:00:00Z",
        )
        self.users[email.lower()] = user
        return user


class FakeSiteAccess:
    def __init__(self) -> None:
        self.visitors: dict[str, set[str]] = {}
        self.fail_next = 0  # number of upcoming calls that fail with 503

    def _maybe_fail(self) -> None:
        if self.fail_next:
            self.fail_next -= 1
            raise GraphError("SharePoint is busy", status=503, code="serverBusy")

    async def add_visitor(self, site_url: str, user: DirectoryUser) -> None:
        self._maybe_fail()
        self.visitors.setdefault(site_url, set()).add(user.user_principal_name)

    async def remove_visitor(self, site_url: str, user: DirectoryUser) -> None:
        self._maybe_fail()
        self.visitors.get(site_url, set()).discard(user.user_principal_name)

    async def is_visitor(self, site_url: str, user: DirectoryUser) -> bool:
        return user.user_principal_name in self.visitors.get(site_url, set())
