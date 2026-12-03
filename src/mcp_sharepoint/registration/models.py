"""Shapes for guest registration: the directory view of a user and the tool results."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class DirectoryUser:
    id: str
    user_principal_name: str
    user_type: str  # "Guest" or "Member"
    mail: str | None = None
    invitation_state: str | None = None  # externalUserState: PendingAcceptance | Accepted
    account_enabled: bool | None = None
    created: str | None = None

    @property
    def is_guest(self) -> bool:
        return self.user_type.lower() == "guest"


class SiteAccess(BaseModel):
    site_url: str
    access: str = Field(description="'read' (Visitors group) or 'none'.")


class GuestStatus(BaseModel):
    email: str
    exists: bool = Field(description="True if a directory account with this email exists.")
    user_id: str | None = None
    user_type: str | None = Field(default=None, description="'Guest' or 'Member'.")
    invitation_state: str | None = Field(
        default=None,
        description="'PendingAcceptance' until the guest redeems the invitation, then 'Accepted'.",
    )
    account_enabled: bool | None = None
    created: str | None = None
    sites: list[SiteAccess] = Field(
        default_factory=list, description="Access to each site this server manages."
    )


class InviteResult(BaseModel):
    guest: GuestStatus
    invited: bool = Field(description="True if a new invitation was created; false if the guest existed.")


class SiteAccessChange(BaseModel):
    email: str
    site_url: str
    access: str = Field(description="Access after the call: 'read' or 'none'.")
    changed: bool = Field(description="False if the guest already had (or already lacked) access.")


class OnboardResult(BaseModel):
    guest: GuestStatus
    invited: bool
    granted: SiteAccessChange
