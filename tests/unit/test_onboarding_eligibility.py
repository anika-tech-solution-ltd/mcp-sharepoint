import pytest

from mcp_sharepoint.onboarding import OnboardingSettings
from mcp_sharepoint.onboarding.eligibility import evaluate, normalise_email, search_query
from mcp_sharepoint.onboarding.models import ShopifyCustomer

pytestmark = pytest.mark.unit

S = OnboardingSettings(_env_file=None, internal_email_domains="anikatech.co.uk")
M = OnboardingSettings(_env_file=None, phone_verified_metafield="custom.phone_verified")


def cust(**kw):
    base = dict(
        id="gid://shopify/Customer/1",
        email="Learner@Example.com",
        email_verified=True,
        phone="+447700900001",
        tags=("phone_verified",),
    )
    return ShopifyCustomer(**{**base, **kw})


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({}, "eligible"),
        ({"tags": ("phone_verified", "entra-onboarded")}, "already_onboarded"),
        ({"tags": ("phone_verified", "ENTRA-ONBOARDING-FAILED")}, "previously_failed"),
        ({"email": None}, "no_email"),
        ({"email": "not-an-email"}, "invalid_email"),
        ({"email": "o'brien@example.com"}, "invalid_email"),
        ({"email_verified": False}, "email_not_verified"),
        ({"phone": None}, "no_phone"),
        ({"tags": ()}, "phone_not_verified"),
        ({"email": "staff@anikatech.co.uk"}, "internal_domain"),
        ({"email": "staff@mail.anikatech.co.uk"}, "internal_domain"),
        ({"email": "someone@notanikatech.co.uk"}, "eligible"),
    ],
)
def test_rule(overrides, reason):
    decision = evaluate(cust(**overrides), S)
    assert decision.reason == reason
    assert decision.eligible is (reason == "eligible")


@pytest.mark.parametrize(
    ("flag", "eligible"), [("true", True), ("TRUE", True), ("false", False), (None, False)]
)
def test_metafield_mode_ignores_tag(flag, eligible):
    assert evaluate(cust(tags=(), phone_flag=flag), M).eligible is eligible


def test_normalise_email():
    assert normalise_email("  A.B@Example.COM ") == "a.b@example.com"
    assert normalise_email("") is None


def test_search_query_prefilters_on_shopify():
    assert search_query(S) == (
        "tag_not:'entra-onboarded' AND tag_not:'entra-onboarding-failed' AND phone:* AND tag:'phone_verified'"
    )
    assert "tag:'phone_verified'" not in search_query(M)


def test_display_name_falls_back_to_email_local_part():
    assert cust(first_name="Asha", last_name="Patel").display_name == "Asha Patel"
    assert cust().display_name == "Learner"
