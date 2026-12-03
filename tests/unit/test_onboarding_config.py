import pytest

from mcp_sharepoint.onboarding import OnboardingSettings

pytestmark = pytest.mark.unit

PEM = "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n-----BEGIN CERTIFICATE-----\ny\n"
LIVE = {
    "backend": "live",
    "shopify_shop": "anikatech.myshopify.com",
    "shopify_client_id": "cid",
    "shopify_client_secret": "csecret",
    "tenant_id": "anikatech.onmicrosoft.com",
    "client_id": "11111111-1111-1111-1111-111111111111",
    "client_certificate_pem": PEM,
    "catalog_site_url": "https://anikatech.sharepoint.com/sites/CourseCatalog/",
}


def make(**kw):
    return OnboardingSettings(_env_file=None, **kw)


def test_defaults_are_safe_fake_backend():
    s = make()
    assert s.backend.value == "fake" and s.onboarded_tag == "entra-onboarded"
    assert s.redirect_url == "https://myapps.microsoft.com"


def test_live_configuration_is_accepted_and_normalised():
    s = make(**LIVE)
    assert s.catalog_site_url == "https://anikatech.sharepoint.com/sites/CourseCatalog"
    assert s.redirect_url == s.catalog_site_url
    summary = s.public_summary()
    assert summary["shopify_auth"] == "client_credentials"
    assert "csecret" not in str(summary) and "PRIVATE KEY" not in str(summary)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"shopify_shop": "anikatech.com"}, "myshopify.com"),
        ({"shopify_access_token": "shpat_x"}, "exactly one Shopify credential"),
        ({"shopify_client_secret": ""}, "exactly one Shopify credential"),
        ({"client_certificate_pem": "not a pem"}, "PEM"),
        ({"tenant_id": ""}, "ONBOARD_TENANT_ID"),
        ({"catalog_site_url": "https://evil.example/sites/x"}, "CATALOG_SITE_URL"),
        ({"invite_redirect_url": "http://insecure.example"}, "https"),
    ],
)
def test_live_configuration_problems_are_reported(override, message):
    with pytest.raises(ValueError, match=message):
        make(**{**LIVE, **override})


def test_production_requires_live_backend():
    with pytest.raises(ValueError, match="production requires"):
        make(environment="production")


@pytest.mark.parametrize("tag", ["bad tag", "x'y", "a" * 41])
def test_tags_are_restricted_because_they_go_into_search_syntax(tag):
    with pytest.raises(ValueError, match="letters, digits"):
        make(onboarded_tag=tag)


def test_tags_must_differ_and_metafield_must_be_namespaced():
    with pytest.raises(ValueError, match="different"):
        make(onboarded_tag="x", failed_tag="x")
    with pytest.raises(ValueError, match=r"namespace.key"):
        make(phone_verified_metafield="justkey")


def test_internal_domains_parse_from_csv(monkeypatch):
    monkeypatch.setenv("ONBOARD_INTERNAL_EMAIL_DOMAINS", "AnikaTech.co.uk, @anikatechsolution.co.uk")
    assert OnboardingSettings(_env_file=None).internal_email_domains == [
        "anikatech.co.uk",
        "anikatechsolution.co.uk",
    ]
