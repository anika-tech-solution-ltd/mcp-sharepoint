"""Guest registration operations behind the ``registration_*`` MCP tools.

Rules enforced here (not left to the caller):

* only external guests are managed: an email that belongs to a member (staff) account, or to a
  blocked/staff email domain, is refused
* site access is only ever *read* (the site's Visitors group), and only on the managed sites
  configured for this server
* every operation is idempotent: inviting an existing guest returns it, granting existing access
  or revoking missing access reports ``changed: false``
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable

from ..graph import GraphError, InvalidInputError, NotFoundError
from .directory import Directory, SiteAccess
from .models import (
    DirectoryUser,
    GuestStatus,
    InviteResult,
    OnboardResult,
    SiteAccessChange,
)
from .models import SiteAccess as SiteAccessModel

_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


class MemberAccountError(GraphError):
    def __init__(self) -> None:
        super().__init__(
            "This email belongs to a member (staff) account; registration tools only manage guests.",
            status=409,
            code="memberAccount",
        )


class RegistrationService:
    def __init__(
        self,
        directory: Directory,
        site_access: SiteAccess,
        *,
        managed_sites: list[str],
        redirect_url: str,
        blocked_email_domains: list[str] | None = None,
        closers: list[Callable[[], Awaitable[None]]] | None = None,
    ) -> None:
        if not managed_sites:
            raise ValueError("at least one managed site is required")
        self.directory = directory
        self.site_access = site_access
        self.managed_sites = managed_sites
        self.catalog_site = managed_sites[0]
        self.redirect_url = redirect_url
        self.blocked_domains = [d.lower().lstrip("@") for d in blocked_email_domains or []]
        self._closers = closers or []

    # --- validation --------------------------------------------------------------------------
    def _email(self, email: str) -> str:
        email = (email or "").strip().lower()
        if not _EMAIL.match(email):
            raise InvalidInputError("Not a valid email address.")
        domain = email.rsplit("@", 1)[1]
        if any(domain == d or domain.endswith("." + d) for d in self.blocked_domains):
            raise InvalidInputError(
                f"Addresses in {domain} are staff accounts and cannot be invited as guests."
            )
        return email

    def check_email(self, email: str) -> str:
        """Normalise and validate an email the way every tool does; raises InvalidInputError."""
        return self._email(email)

    def _site(self, site_url: str | None) -> str:
        if not site_url:
            return self.catalog_site
        wanted = site_url.strip().rstrip("/").lower()
        for site in self.managed_sites:
            if site.lower() == wanted:
                return site
        raise InvalidInputError(
            "This server does not manage that site. Managed sites: " + ", ".join(self.managed_sites)
        )

    async def _guest(self, email: str) -> DirectoryUser:
        user = await self.directory.find_user_by_email(email)
        if user is None:
            raise NotFoundError("No guest account for this email. Invite the guest first.")
        if not user.is_guest:
            raise MemberAccountError()
        return user

    # --- operations ----------------------------------------------------------------------------
    async def status(self, email: str) -> GuestStatus:
        email = self._email(email)
        user = await self.directory.find_user_by_email(email)
        if user is None:
            return GuestStatus(email=email, exists=False)
        return await self._status(email, user)

    async def _status(self, email: str, user: DirectoryUser) -> GuestStatus:
        sites = []
        if user.is_guest:
            for site in self.managed_sites:
                has = await self.site_access.is_visitor(site, user)
                sites.append(SiteAccessModel(site_url=site, access="read" if has else "none"))
        return GuestStatus(
            email=email,
            exists=True,
            user_id=user.id,
            user_type=user.user_type,
            invitation_state=user.invitation_state,
            account_enabled=user.account_enabled,
            created=user.created,
            sites=sites,
        )

    async def _invite(self, email: str, display_name: str | None) -> tuple[DirectoryUser, bool]:
        user = await self.directory.find_user_by_email(email)
        if user is None:
            name = (display_name or "").strip() or email.split("@")[0]
            return await self.directory.invite_guest(email, name, self.redirect_url), True
        if not user.is_guest:
            raise MemberAccountError()
        return user, False

    async def invite(self, email: str, display_name: str | None = None) -> InviteResult:
        email = self._email(email)
        user, invited = await self._invite(email, display_name)
        return InviteResult(guest=await self._status(email, user), invited=invited)

    async def grant(self, email: str, site_url: str | None = None) -> SiteAccessChange:
        email, site = self._email(email), self._site(site_url)
        user = await self._guest(email)
        return await self._grant(email, site, user)

    async def _grant(self, email: str, site: str, user: DirectoryUser) -> SiteAccessChange:
        if await self.site_access.is_visitor(site, user):
            return SiteAccessChange(email=email, site_url=site, access="read", changed=False)
        await self.site_access.add_visitor(site, user)
        return SiteAccessChange(email=email, site_url=site, access="read", changed=True)

    async def revoke(self, email: str, site_url: str) -> SiteAccessChange:
        email, site = self._email(email), self._site(site_url)
        user = await self.directory.find_user_by_email(email)
        if user is None:
            return SiteAccessChange(email=email, site_url=site, access="none", changed=False)
        if not user.is_guest:
            raise MemberAccountError()
        if not await self.site_access.is_visitor(site, user):
            return SiteAccessChange(email=email, site_url=site, access="none", changed=False)
        await self.site_access.remove_visitor(site, user)
        return SiteAccessChange(email=email, site_url=site, access="none", changed=True)

    async def onboard(self, email: str, display_name: str | None = None) -> OnboardResult:
        """Invite (if needed) and grant read access to the catalog site, in one idempotent call."""
        email = self._email(email)
        user, invited = await self._invite(email, display_name)
        granted = await self._grant(email, self.catalog_site, user)
        return OnboardResult(guest=await self._status(email, user), invited=invited, granted=granted)

    async def aclose(self) -> None:
        for close in self._closers:
            await close()
