import time

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from mcp_sharepoint.config import Settings
from mcp_sharepoint.security import EntraTokenVerifier
from tests.helpers import (
    ALLOWED_DOMAIN,
    API_CLIENT_ID,
    AUDIENCE,
    AUTOMATION_APP_ID,
    CALLER_APP_ID,
    OTHER_TENANT_ID,
    TENANT_ID,
    TokenFactory,
    make_verifier,
)

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def factory():
    return TokenFactory()


@pytest.fixture
def verifier(factory):
    return make_verifier(factory)


async def test_accepts_user_from_allowed_domain(verifier, factory):
    token = factory.user_token()
    result = await verifier.verify_token(token)
    assert result is not None
    assert result.client_id == CALLER_APP_ID
    assert result.subject == "user-oid-1"
    assert result.scopes == [f"{AUDIENCE}/access_as_user"]
    assert result.claims["principal_kind"] == "user"
    assert result.claims["principal_name"] == f"arvind@{ALLOWED_DOMAIN}"


async def test_accepts_v1_token_with_api_uri_audience_and_sts_issuer(verifier, factory):
    token = factory.user_token(
        aud=AUDIENCE,
        iss=f"https://sts.windows.net/{TENANT_ID}/",
        preferred_username=None,
        upn=f"jane@{ALLOWED_DOMAIN}",
        azp=None,
        appid=CALLER_APP_ID,
        ver="1.0",
    )
    result = await verifier.verify_token(token)
    assert result is not None and result.claims["principal_name"] == f"jane@{ALLOWED_DOMAIN}"


async def test_accepts_allowed_automation_app(verifier, factory):
    result = await verifier.verify_token(factory.app_token())
    assert result is not None
    assert result.claims["principal_kind"] == "app"
    assert result.client_id == AUTOMATION_APP_ID


@pytest.mark.parametrize(
    ("overrides", "why"),
    [
        ({"preferred_username": "mallory@gmail.com"}, "domain not allowed"),
        ({"preferred_username": f"user_gmail.com#EXT#@{ALLOWED_DOMAIN}"}, "guest UPN"),
        ({"preferred_username": None}, "no user name claim"),
        ({"scp": "User.Read"}, "missing scope"),
        ({"aud": "api://some-other-api"}, "wrong audience"),
        ({"aud": "00000003-0000-0000-c000-000000000000"}, "graph token replayed"),
        ({"tid": OTHER_TENANT_ID}, "foreign tenant id"),
        ({"iss": f"https://login.microsoftonline.com/{OTHER_TENANT_ID}/v2.0"}, "foreign issuer"),
        ({"iss": "https://evil.example.com/v2.0"}, "unknown issuer"),
        ({"exp": int(time.time()) - 3600}, "expired"),
        ({"nbf": int(time.time()) + 3600}, "not yet valid"),
        ({"tid": None}, "missing tid"),
    ],
)
async def test_rejects_bad_user_tokens(verifier, factory, overrides, why):
    assert await verifier.verify_token(factory.user_token(**overrides)) is None, why


@pytest.mark.parametrize(
    ("overrides", "why"),
    [
        ({"azp": "55555555-aaaa-bbbb-cccc-000000000005"}, "app not allowlisted"),
        ({"roles": ["Something.Else"]}, "missing app role"),
        ({"roles": None}, "no roles"),
    ],
)
async def test_rejects_bad_app_tokens(verifier, factory, overrides, why):
    assert await verifier.verify_token(factory.app_token(**overrides)) is None, why


async def test_rejects_token_signed_by_unknown_key(verifier, factory):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert await verifier.verify_token(factory.sign(factory.user_claims(), key=other_key)) is None


async def test_rejects_unknown_kid(verifier, factory):
    assert await verifier.verify_token(factory.sign(factory.user_claims(), kid="rotated-away")) is None


async def test_rejects_hs256_alg_confusion(verifier, factory):
    import jwt

    forged = jwt.encode(
        factory.user_claims(),
        "shared-secret-guess-padded-to-32-bytes!",
        algorithm="HS256",
        headers={"kid": factory.kid},
    )
    assert await verifier.verify_token(forged) is None


@pytest.mark.parametrize("garbage", ["", "not-a-jwt", "a.b.c", "Bearer x"])
async def test_rejects_garbage(verifier, garbage):
    assert await verifier.verify_token(garbage) is None


async def test_empty_domain_allowlist_fails_closed(factory):
    v = make_verifier(factory, allowed_email_domains=[])
    assert await v.verify_token(factory.user_token()) is None


async def test_no_app_allowlist_rejects_all_app_tokens(factory):
    v = make_verifier(factory, allowed_client_app_ids=[])
    assert await v.verify_token(factory.app_token()) is None


def test_audiences_include_bare_guid_for_api_uri():
    v = EntraTokenVerifier(
        audience=AUDIENCE, tenant_ids=[TENANT_ID], allowed_email_domains=[], jwks_client=object()
    )
    assert v.audiences == [AUDIENCE, API_CLIENT_ID]


def test_requires_tenant():
    with pytest.raises(ValueError):
        EntraTokenVerifier(audience=AUDIENCE, tenant_ids=[], allowed_email_domains=[], jwks_client=object())


def test_from_settings_uses_single_tenant_key_endpoint():
    s = Settings(
        _env_file=None,
        auth_mode="entra",
        auth_audience=AUDIENCE,
        tenant_id=TENANT_ID,
        allowed_email_domains=[ALLOWED_DOMAIN],
    )
    v = EntraTokenVerifier.from_settings(s)
    assert v._jwks.uri == f"https://login.microsoftonline.com/{TENANT_ID}/discovery/v2.0/keys"
    assert v.allowed_email_domains == [ALLOWED_DOMAIN]
