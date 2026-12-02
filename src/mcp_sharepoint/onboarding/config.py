"""Configuration for the guest onboarding worker (environment variables prefixed ``ONBOARD_``).

On Google Cloud the secrets (Shopify client secret, Entra certificate) are injected from
Secret Manager as environment variables, exactly like the MCP server.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from ..config import ConfigError, Environment

CsvList = Annotated[list[str], NoDecode]

_SHOP_DOMAIN = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")
_SHAREPOINT_SITE = re.compile(r"^https://[a-z0-9-]+\.sharepoint\.com/(sites|teams)/[^/?#]+$", re.IGNORECASE)
_METAFIELD = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
_TAG = re.compile(r"^[A-Za-z0-9_-]{1,40}$")  # tags are interpolated into Shopify search syntax


class OnboardingBackend(StrEnum):
    FAKE = "fake"  # in-memory Shopify / Entra / SharePoint, for local runs and tests
    LIVE = "live"


class OnboardingSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ONBOARD_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.LOCAL
    backend: OnboardingBackend = OnboardingBackend.FAKE
    dry_run: bool = False
    log_level: str = "INFO"

    # --- Shopify (source of registrations) -----------------------------------------------------
    shopify_shop: str = ""  # e.g. anikatech.myshopify.com
    shopify_api_version: str = "2026-10"
    # Dev Dashboard app installed on the store: client credentials grant (24h tokens).
    shopify_client_id: str = ""
    shopify_client_secret: SecretStr = SecretStr("")
    # Alternative for an existing admin-created custom app (shpat_...). Leave empty otherwise.
    shopify_access_token: SecretStr = SecretStr("")

    # --- Eligibility rule ------------------------------------------------------------------------
    # How Shopify records "mobile number verified". Exactly one is used: the metafield
    # ("namespace.key", value must be true) if set, otherwise the tag.
    phone_verified_tag: str = "phone_verified"
    phone_verified_metafield: str = ""
    onboarded_tag: str = "entra-onboarded"
    failed_tag: str = "entra-onboarding-failed"
    # Customers whose email is in one of these domains are never invited (they are staff).
    internal_email_domains: CsvList = Field(default_factory=list)
    max_invites_per_run: int = Field(default=50, ge=1, le=500)
    max_customers_scanned: int = Field(default=1000, ge=1, le=20000)

    # --- Entra ID (onboarding app; NOT the MCP server's app) -------------------------------------
    tenant_id: str = ""
    client_id: str = ""
    # PEM bundle: private key + certificate. Required: SharePoint REST app-only rejects secrets.
    client_certificate_pem: SecretStr = SecretStr("")
    authority_host: str = "https://login.microsoftonline.com"
    graph_base_url: str = "https://graph.microsoft.com/v1.0"
    send_invitation_email: bool = True

    # --- SharePoint --------------------------------------------------------------------------------
    catalog_site_url: str = ""  # https://anikatech.sharepoint.com/sites/CourseCatalog
    invite_redirect_url: str = ""  # where the invitation email lands; defaults to the catalog site

    @field_validator("internal_email_domains", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [v.strip().lower().lstrip("@") for v in value.split(",") if v.strip()]
        return value

    @field_validator("shopify_shop", "catalog_site_url", "invite_redirect_url", mode="after")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def _validate(self) -> OnboardingSettings:
        problems: list[str] = []
        if self.phone_verified_metafield and not _METAFIELD.match(self.phone_verified_metafield):
            problems.append("ONBOARD_PHONE_VERIFIED_METAFIELD must look like 'namespace.key'")
        if not self.phone_verified_metafield and not self.phone_verified_tag:
            problems.append("set ONBOARD_PHONE_VERIFIED_TAG or ONBOARD_PHONE_VERIFIED_METAFIELD")
        for name in ("phone_verified_tag", "onboarded_tag", "failed_tag"):
            value = getattr(self, name)
            if value and not _TAG.match(value):
                problems.append(f"ONBOARD_{name.upper()} may only contain letters, digits, '-' and '_'")
        if self.onboarded_tag == self.failed_tag or not self.onboarded_tag or not self.failed_tag:
            problems.append("ONBOARD_ONBOARDED_TAG and ONBOARD_FAILED_TAG must be set and different")
        if self.environment is Environment.PRODUCTION and self.backend is not OnboardingBackend.LIVE:
            problems.append("production requires ONBOARD_BACKEND=live")
        if self.backend is OnboardingBackend.LIVE:
            if not _SHOP_DOMAIN.match(self.shopify_shop):
                problems.append("ONBOARD_SHOPIFY_SHOP must be <store>.myshopify.com")
            has_cc = bool(self.shopify_client_id and self.shopify_client_secret.get_secret_value())
            has_token = bool(self.shopify_access_token.get_secret_value())
            if has_cc == has_token:
                problems.append(
                    "configure exactly one Shopify credential: ONBOARD_SHOPIFY_CLIENT_ID + "
                    "ONBOARD_SHOPIFY_CLIENT_SECRET, or ONBOARD_SHOPIFY_ACCESS_TOKEN"
                )
            for name in ("tenant_id", "client_id"):
                if not getattr(self, name):
                    problems.append(f"ONBOARD_{name.upper()} is required")
            if "BEGIN" not in self.client_certificate_pem.get_secret_value():
                problems.append("ONBOARD_CLIENT_CERTIFICATE_PEM must hold the PEM private key + certificate")
            if not _SHAREPOINT_SITE.match(self.catalog_site_url):
                problems.append(
                    "ONBOARD_CATALOG_SITE_URL must be https://<tenant>.sharepoint.com/sites/<name>"
                )
        if self.invite_redirect_url and not self.invite_redirect_url.startswith("https://"):
            problems.append("ONBOARD_INVITE_REDIRECT_URL must be https")
        if problems:
            raise ConfigError("Invalid onboarding configuration: " + "; ".join(problems))
        return self

    @property
    def redirect_url(self) -> str:
        return self.invite_redirect_url or self.catalog_site_url or "https://myapps.microsoft.com"

    def public_summary(self) -> dict[str, object]:
        """Non-secret view of the configuration, for logs and ``onboard check-config``."""
        return {
            "environment": self.environment.value,
            "backend": self.backend.value,
            "dry_run": self.dry_run,
            "shopify_shop": self.shopify_shop,
            "shopify_auth": "client_credentials" if self.shopify_client_id else "access_token",
            "phone_verified": (
                f"metafield {self.phone_verified_metafield}"
                if self.phone_verified_metafield
                else f"tag {self.phone_verified_tag}"
            ),
            "onboarded_tag": self.onboarded_tag,
            "failed_tag": self.failed_tag,
            "internal_email_domains": self.internal_email_domains,
            "tenant_id": self.tenant_id,
            "client_id": self.client_id,
            "catalog_site_url": self.catalog_site_url,
            "invite_redirect_url": self.redirect_url,
            "send_invitation_email": self.send_invitation_email,
            "max_invites_per_run": self.max_invites_per_run,
        }
