"""Validation of Microsoft Entra ID bearer tokens presented by MCP clients.

A token is accepted only if ALL of these hold:
  1. Signature is valid against the tenant's published signing keys (RS256).
  2. ``aud`` is this server's API (``api://<client-id>`` or the bare client id).
  3. ``iss`` / ``tid`` belong to an allowed tenant; token is not expired.
  4. Either
     - delegated (user) token: has the required scope in ``scp`` AND the user's sign-in name
       is in an allowed email domain, or
     - app-only token: the calling app id is in the allowlist AND holds the required app role.

Rejected tokens produce a 401 from the MCP SDK's bearer middleware. The reason is logged
(without the token) for troubleshooting.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import anyio
import jwt
from mcp.server.auth.provider import AccessToken

from ..config import Settings
from .allowlist import email_domain, email_domain_allowed

logger = logging.getLogger("mcp_sharepoint.security")

_USER_NAME_CLAIMS = ("preferred_username", "upn", "email", "unique_name")


class TokenRejected(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    kind: str  # "user" | "app"
    id: str  # oid
    name: str | None  # UPN for users, app id for apps
    tenant_id: str
    client_app_id: str


class EntraTokenVerifier:
    def __init__(
        self,
        *,
        audience: str,
        tenant_ids: list[str],
        allowed_email_domains: list[str],
        allowed_client_app_ids: list[str] | None = None,
        required_scope: str = "access_as_user",
        app_role: str = "MCP.Access",
        authority_host: str = "https://login.microsoftonline.com",
        jwks_client: jwt.PyJWKClient | None = None,
        leeway_seconds: int = 60,
    ) -> None:
        if not tenant_ids:
            raise ValueError("At least one allowed tenant id is required")
        self.audiences = _audiences(audience)
        self.full_scope = f"{audience.rstrip('/')}/{required_scope}" if required_scope else None
        self.tenant_ids = {t.lower() for t in tenant_ids}
        self.allowed_email_domains = [d.lower() for d in allowed_email_domains]
        self.allowed_client_app_ids = {a.lower() for a in (allowed_client_app_ids or [])}
        self.required_scope = required_scope
        self.app_role = app_role
        self.leeway = leeway_seconds
        authority = authority_host.rstrip("/")
        self.issuers = {
            iss
            for tid in self.tenant_ids
            for iss in (f"{authority}/{tid}/v2.0", f"https://sts.windows.net/{tid}/")
        }
        key_tenant = next(iter(self.tenant_ids)) if len(self.tenant_ids) == 1 else "common"
        self._jwks = jwks_client or jwt.PyJWKClient(
            f"{authority}/{key_tenant}/discovery/v2.0/keys", cache_keys=True, lifespan=3600
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> EntraTokenVerifier:
        return cls(
            audience=settings.auth_audience,
            tenant_ids=settings.effective_allowed_tenant_ids,
            allowed_email_domains=settings.allowed_email_domains,
            allowed_client_app_ids=settings.allowed_client_app_ids,
            required_scope=settings.auth_scope,
            app_role=settings.auth_app_role,
            authority_host=settings.graph_authority_host,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = await anyio.to_thread.run_sync(self.decode, token)
            principal = self.authorize(claims)
        except (jwt.PyJWTError, TokenRejected) as exc:
            logger.warning("Rejected bearer token: %s", exc)
            return None

        scopes = [self.full_scope] if self.full_scope else []
        return AccessToken(
            token=token,
            client_id=principal.client_app_id,
            scopes=scopes,
            expires_at=claims.get("exp"),
            subject=principal.id,
            claims={
                "principal_kind": principal.kind,
                "principal_name": principal.name,
                "tid": principal.tenant_id,
                "oid": principal.id,
                "iss": claims.get("iss"),
                # App roles (users assigned in the enterprise app, or apps granted the permission).
                "roles": [str(r) for r in claims.get("roles") or []],
            },
        )

    # -- steps (public for unit tests) -------------------------------------------------
    def decode(self, token: str) -> dict[str, Any]:
        signing_key = self._jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=self.audiences,
            leeway=self.leeway,
            options={"require": ["exp", "iss", "aud", "tid"]},
        )
        if claims["iss"] not in self.issuers:
            raise TokenRejected(f"issuer not allowed: {claims['iss']}")
        if str(claims["tid"]).lower() not in self.tenant_ids:
            raise TokenRejected("tenant not allowed")
        return claims

    def authorize(self, claims: dict[str, Any]) -> Principal:
        client_app_id = str(claims.get("azp") or claims.get("appid") or "").lower()
        oid = str(claims.get("oid") or claims.get("sub") or "")
        tid = str(claims["tid"]).lower()

        if "scp" in claims:  # delegated: a signed-in user
            scopes = str(claims["scp"]).split()
            if self.required_scope and self.required_scope not in scopes:
                raise TokenRejected(f"missing required scope '{self.required_scope}'")
            user = next((claims[c] for c in _USER_NAME_CLAIMS if claims.get(c)), None)
            if not email_domain_allowed(user, self.allowed_email_domains):
                raise TokenRejected(f"user domain not allowed: {email_domain(user)!r}")
            return Principal("user", oid, str(user), tid, client_app_id)

        # app-only (client credentials): no scp, roles carry the permission
        if not client_app_id or client_app_id not in self.allowed_client_app_ids:
            raise TokenRejected(f"app-only caller not allowed: {client_app_id!r}")
        if self.app_role and self.app_role not in (claims.get("roles") or []):
            raise TokenRejected(f"app-only caller missing role '{self.app_role}'")
        return Principal("app", oid, client_app_id, tid, client_app_id)


def _audiences(audience: str) -> list[str]:
    audience = audience.rstrip("/")
    values = [audience]
    if audience.startswith("api://"):
        bare = audience.removeprefix("api://")
        if len(bare) == 36 and bare.count("-") == 4:  # api://<client-guid> -> v2 tokens use the guid
            values.append(bare)
    return values
