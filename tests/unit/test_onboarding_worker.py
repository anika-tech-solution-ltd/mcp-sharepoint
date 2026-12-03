import logging

import pytest

from mcp_sharepoint.onboarding import OnboardingSettings, OnboardingWorker
from mcp_sharepoint.onboarding.fakes import FakeCustomerSource, FakeDirectory, FakeSiteAccess
from mcp_sharepoint.onboarding.models import Outcome, ShopifyCustomer
from mcp_sharepoint.registration.models import DirectoryUser

pytestmark = pytest.mark.unit

SITE = "https://anikatech.sharepoint.com/sites/CourseCatalog"


def settings(**kw):
    return OnboardingSettings(
        _env_file=None, catalog_site_url=SITE, internal_email_domains="anikatech.co.uk", **kw
    )


def cust(n, email=None, **kw):
    base = dict(
        id=f"gid://shopify/Customer/{n}",
        email=email or f"user{n}@example.com",
        email_verified=True,
        phone="+447700900000",
        first_name="User",
        last_name=str(n),
        tags=("phone_verified",),
    )
    return ShopifyCustomer(**{**base, **kw})


def make(customers, **kw):
    src, d, sa = FakeCustomerSource(customers), FakeDirectory(), FakeSiteAccess()
    return OnboardingWorker(settings(**kw), src, d, sa), src, d, sa


async def test_new_customer_is_invited_granted_and_tagged():
    w, src, d, sa = make([cust(1)])
    summary = await w.run()
    [r] = summary.results
    assert (r.outcome, r.invited) == (Outcome.ONBOARDED, True)
    assert d.invitations == ["user1@example.com"]
    assert sa.visitors[SITE] == {"user1_example.com#EXT#@anikatech.onmicrosoft.com"}
    assert src.customers_by_id[r.customer_id].has_tag("entra-onboarded")
    assert summary.ok


async def test_second_run_does_nothing_because_customer_is_tagged():
    w, _src, d, _ = make([cust(1)])
    await w.run()
    summary = await w.run()
    assert summary.results[0].reason == "already_onboarded"
    assert len(d.invitations) == 1


async def test_existing_guest_is_reused_not_reinvited():
    w, _, d, sa = make([cust(1)])
    d.users["user1@example.com"] = DirectoryUser("g-old", "user1_example.com#EXT#@t", "Guest")
    [r] = (await w.run()).results
    assert (r.outcome, r.invited, r.guest_id) == (Outcome.ONBOARDED, False, "g-old")
    assert d.invitations == [] and sa.visitors[SITE] == {"user1_example.com#EXT#@t"}


async def test_email_matching_a_staff_account_is_failed_permanently():
    w, src, d, sa = make([cust(1, email="boss@example.com")])
    d.users["boss@example.com"] = DirectoryUser("m1", "boss@anikatech.co.uk", "Member")
    [r] = (await w.run()).results
    assert (r.outcome, r.reason) == (Outcome.FAILED_PERMANENT, "matches_internal_user")
    assert src.customers_by_id[r.customer_id].has_tag("entra-onboarding-failed")
    assert SITE not in sa.visitors


async def test_entra_rejecting_the_address_is_permanent():
    w, _src, d, _ = make([cust(1)])
    d.reject_emails.add("user1@example.com")
    [r] = (await w.run()).results
    assert r.outcome is Outcome.FAILED_PERMANENT and "BadRequest" in r.reason


async def test_transient_failure_is_retried_on_next_run_without_reinviting():
    w, src, d, sa = make([cust(1)])
    sa.fail_next = 1
    first = await w.run()
    assert first.results[0].outcome is Outcome.FAILED_RETRY and not first.ok
    assert not src.customers_by_id["gid://shopify/Customer/1"].tags.__contains__("entra-onboarded")
    second = await w.run()
    assert second.results[0].outcome is Outcome.ONBOARDED and second.results[0].invited is False
    assert d.invitations == ["user1@example.com"]  # invited once only


async def test_graph_outage_is_retryable():
    w, _, d, _ = make([cust(1)])
    d.unavailable = True
    assert (await w.run()).results[0].outcome is Outcome.FAILED_RETRY


async def test_shopify_tagging_failure_is_retryable():
    w, src, _, _ = make([cust(1)])
    src.fail_tagging = True
    r = (await w.run()).results[0]
    assert r.outcome is Outcome.FAILED_RETRY and r.reason.startswith("shopify")


async def test_permanent_failure_with_tagging_outage_stays_retryable():
    w, src, d, _ = make([cust(1)])
    d.reject_emails.add("user1@example.com")
    src.fail_tagging = True
    assert (await w.run()).results[0].outcome is Outcome.FAILED_RETRY


async def test_dry_run_changes_nothing():
    w, src, d, sa = make([cust(1), cust(2)])
    d.users["user2@example.com"] = DirectoryUser("g2", "u2", "Guest")
    summary = await w.run(dry_run=True)
    assert [r.reason for r in summary.results] == ["new_guest", "existing_guest"]
    assert all(r.outcome is Outcome.WOULD_ONBOARD for r in summary.results)
    assert d.invitations == [] and sa.visitors == {} and src.tag_calls == []


async def test_run_limit_defers_the_rest():
    w, _, d, _ = make([cust(i) for i in range(1, 5)], max_invites_per_run=2)
    summary = await w.run()
    assert [r.outcome for r in summary.results] == [Outcome.ONBOARDED] * 2 + [Outcome.DEFERRED] * 2
    assert len(d.invitations) == 2


async def test_ineligible_customers_are_skipped_with_reason():
    w, _, d, _ = make([cust(1, email_verified=False), cust(2, email="me@anikatech.co.uk")])
    assert [r.reason for r in (await w.run()).results] == ["email_not_verified", "internal_domain"]
    assert d.invitations == []


async def test_logs_never_contain_email_or_phone(caplog):
    caplog.set_level(logging.DEBUG, logger="mcp_sharepoint.onboarding")
    w, *_ = make([cust(1), cust(2, email_verified=False)])
    await w.run()
    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "user1@example.com" not in text and "+447700900000" not in text
    assert "gid://shopify/Customer/1" in text
