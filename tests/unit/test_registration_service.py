import pytest

from mcp_sharepoint.graph import GraphError, InvalidInputError, NotFoundError
from mcp_sharepoint.registration.fakes import FakeDirectory, FakeSiteAccess
from mcp_sharepoint.registration.models import DirectoryUser
from mcp_sharepoint.registration.service import MemberAccountError, RegistrationService

pytestmark = pytest.mark.unit

CAT = "https://t.sharepoint.com/sites/CourseCatalog"
PY = "https://t.sharepoint.com/sites/Python101"


def make(**members):
    d, sa = FakeDirectory(members), FakeSiteAccess()
    svc = RegistrationService(
        d, sa, managed_sites=[CAT, PY], redirect_url=CAT, blocked_email_domains=["@staff.co.uk"]
    )
    return svc, d, sa


async def test_onboard_new_learner_invites_once_and_grants_catalog_only():
    svc, d, sa = make()
    r = await svc.onboard(" New@Example.com ", "New Learner")
    assert r.invited and r.granted.changed and r.guest.email == "new@example.com"
    assert [s.access for s in r.guest.sites] == ["read", "none"]
    again = await svc.onboard("new@example.com")
    assert not again.invited and not again.granted.changed
    assert d.invitations == ["new@example.com"]
    assert sa.visitors == {CAT: {"new_example.com#EXT#@anikatech.onmicrosoft.com"}}


async def test_invite_uses_redirect_and_default_display_name(monkeypatch):
    svc, d, _ = make()
    seen = {}
    original = d.invite_guest

    async def spy(email, name, redirect):
        seen.update(name=name, redirect=redirect)
        return await original(email, name, redirect)

    monkeypatch.setattr(d, "invite_guest", spy)
    await svc.invite("asha@example.com", "  ")
    assert seen == {"name": "asha", "redirect": CAT}


@pytest.mark.parametrize(
    "email", ["", "nope", "a@b", "x@staff.co.uk", "x@mail.staff.co.uk", "o'b@example.com"]
)
async def test_bad_or_staff_emails_are_rejected(email):
    svc, d, _ = make()
    with pytest.raises(InvalidInputError):
        await svc.onboard(email)
    assert d.invitations == []


async def test_member_accounts_are_never_touched():
    member = DirectoryUser("m", "sam@t.com", "Member", mail="sam@partner.example")
    svc, _, sa = make(**{"sam@partner.example": member})
    for call in (
        svc.invite("sam@partner.example"),
        svc.grant("sam@partner.example"),
        svc.revoke("sam@partner.example", PY),
    ):
        with pytest.raises(MemberAccountError):
            await call
    status = await svc.status("sam@partner.example")
    assert status.user_type == "Member" and status.sites == []
    assert sa.visitors == {}


async def test_grant_requires_existing_guest_and_managed_site():
    svc, _, _ = make()
    with pytest.raises(NotFoundError):
        await svc.grant("ghost@example.com", PY)
    await svc.invite("g@example.com")
    with pytest.raises(InvalidInputError, match="Managed sites"):
        await svc.grant("g@example.com", "https://t.sharepoint.com/sites/HR")
    assert (await svc.grant("g@example.com", PY.upper() + "/")).site_url == PY


async def test_revoke_is_idempotent_and_tolerates_unknown_emails():
    svc, _, _sa = make()
    assert (await svc.revoke("ghost@example.com", PY)).changed is False
    await svc.onboard("g@example.com")
    await svc.grant("g@example.com", PY)
    assert (await svc.revoke("g@example.com", PY)).changed is True
    assert (await svc.revoke("g@example.com", PY)).changed is False
    assert (await svc.status("g@example.com")).sites[0].access == "read"  # catalog untouched


async def test_status_for_unknown_email():
    svc, _, _ = make()
    s = await svc.status("ghost@example.com")
    assert s.exists is False and s.sites == []


async def test_backend_errors_propagate():
    svc, _, sa = make()
    await svc.invite("g@example.com")
    sa.fail_next = 1
    with pytest.raises(GraphError) as info:
        await svc.grant("g@example.com", PY)
    assert info.value.status == 503


def test_requires_a_managed_site():
    with pytest.raises(ValueError):
        RegistrationService(FakeDirectory(), FakeSiteAccess(), managed_sites=[], redirect_url=CAT)


async def test_aclose_runs_closers():
    closed = []

    async def close():
        closed.append(1)

    svc = RegistrationService(
        FakeDirectory(), FakeSiteAccess(), managed_sites=[CAT], redirect_url=CAT, closers=[close]
    )
    await svc.aclose()
    assert closed == [1]
