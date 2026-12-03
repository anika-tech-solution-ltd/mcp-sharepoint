"""Test helpers shared across suites (importable as ``tests.helpers``)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures"
GRAPH = "https://graph.microsoft.com/v1.0"

HR_SITE_ID = (
    "contoso.sharepoint.com,22222222-2222-2222-2222-222222222222,bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
)


def graph_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / "graph" / f"{name}.json").read_text(encoding="utf-8"))


# --- Entra ID token factory ------------------------------------------------------------
TENANT_ID = "11111111-aaaa-bbbb-cccc-000000000001"
OTHER_TENANT_ID = "99999999-aaaa-bbbb-cccc-000000000009"
API_CLIENT_ID = "22222222-aaaa-bbbb-cccc-000000000002"
AUDIENCE = f"api://{API_CLIENT_ID}"
CALLER_APP_ID = "33333333-aaaa-bbbb-cccc-000000000003"
AUTOMATION_APP_ID = "44444444-aaaa-bbbb-cccc-000000000004"
ALLOWED_DOMAIN = "anikatechsolution.co.uk"


class TokenFactory:
    """Mints RS256 JWTs shaped like Entra ID v2 access tokens, plus a matching key source."""

    def __init__(self) -> None:
        import time

        from cryptography.hazmat.primitives.asymmetric import rsa

        self._time = time
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_key = self.private_key.public_key()
        self.kid = "test-key-1"

    # Duck-types jwt.PyJWKClient for EntraTokenVerifier
    def get_signing_key_from_jwt(self, token: str):
        import jwt

        header = jwt.get_unverified_header(token)
        if header.get("kid") != self.kid:
            raise jwt.PyJWKClientError("Unable to find a signing key that matches")

        class _Key:
            key = self.public_key

        return _Key()

    def user_claims(self, **overrides) -> dict:
        now = int(self._time.time())
        claims = {
            "aud": API_CLIENT_ID,
            "iss": f"https://login.microsoftonline.com/{TENANT_ID}/v2.0",
            "tid": TENANT_ID,
            "iat": now,
            "nbf": now,
            "exp": now + 3600,
            "azp": CALLER_APP_ID,
            "oid": "user-oid-1",
            "sub": "user-sub-1",
            "scp": "access_as_user",
            "preferred_username": f"arvind@{ALLOWED_DOMAIN}",
            "name": "Arvind Gupta",
            "ver": "2.0",
        }
        claims.update(overrides)
        return {k: v for k, v in claims.items() if v is not None}

    def app_claims(self, **overrides) -> dict:
        claims = self.user_claims(
            scp=None,
            preferred_username=None,
            name=None,
            azp=AUTOMATION_APP_ID,
            roles=["MCP.Access"],
            oid="app-sp-oid",
        )
        claims.update(overrides)
        return {k: v for k, v in claims.items() if v is not None}

    def sign(self, claims: dict, *, kid: str | None = None, key=None, alg: str = "RS256") -> str:
        import jwt

        return jwt.encode(claims, key or self.private_key, algorithm=alg, headers={"kid": kid or self.kid})

    def user_token(self, **overrides) -> str:
        return self.sign(self.user_claims(**overrides))

    def app_token(self, **overrides) -> str:
        return self.sign(self.app_claims(**overrides))


def make_verifier(factory: TokenFactory, **overrides):
    from mcp_sharepoint.security import EntraTokenVerifier

    kwargs = dict(
        audience=AUDIENCE,
        tenant_ids=[TENANT_ID],
        allowed_email_domains=[ALLOWED_DOMAIN],
        allowed_client_app_ids=[AUTOMATION_APP_ID],
        jwks_client=factory,
    )
    kwargs.update(overrides)
    return EntraTokenVerifier(**kwargs)
