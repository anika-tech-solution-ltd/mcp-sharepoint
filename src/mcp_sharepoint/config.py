"""Runtime configuration.

All settings come from environment variables prefixed ``MCPSP_`` (or a local ``.env`` file).
On Google Cloud Run, secret values (Graph client id / secret) are injected as environment
variables from Secret Manager, so the application never talks to the vault directly.
"""

from __future__ import annotations

import re
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

if TYPE_CHECKING:
    from .services.records_schema import RecordsSchema


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


class Backend(StrEnum):
    FAKE = "fake"
    GRAPH = "graph"


class AuthMode(StrEnum):
    NONE = "none"
    ENTRA = "entra"


CsvList = Annotated[list[str], NoDecode]
_SHAREPOINT_SITE = re.compile(r"^https://[a-z0-9-]+\.sharepoint\.com/(sites|teams)/[^/?#']+$", re.IGNORECASE)


class ConfigError(ValueError):
    """Raised when the configuration is unsafe or incomplete for the chosen environment."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MCPSP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.LOCAL
    backend: Backend = Backend.FAKE

    # Microsoft Graph (outbound, app-only)
    tenant_id: str = ""
    graph_client_id: str = ""
    graph_client_secret: SecretStr = SecretStr("")
    graph_base_url: str = "https://graph.microsoft.com/v1.0"
    graph_authority_host: str = "https://login.microsoftonline.com"
    graph_timeout_seconds: float = 30.0
    graph_max_retries: int = Field(default=3, ge=0, le=10)

    # Inbound auth (who may call this server)
    auth_mode: AuthMode = AuthMode.NONE
    auth_audience: str = ""
    auth_scope: str = "access_as_user"
    auth_app_role: str = "MCP.Access"
    allowed_email_domains: CsvList = Field(default_factory=list)
    allowed_tenant_ids: CsvList = Field(default_factory=list)
    allowed_client_app_ids: CsvList = Field(default_factory=list)

    # Network / browser allowlists
    allowed_origins: CsvList = Field(default_factory=list)
    allowed_hosts: CsvList = Field(default_factory=list)

    # Server
    host: str = "127.0.0.1"
    port: int = 8080
    public_base_url: str = ""
    mcp_path: str = "/mcp"
    enable_console: bool = False
    log_level: str = "INFO"

    # Registration tools (write): invite guests and manage site read access. Off by default.
    # They use a SEPARATE Entra app (certificate auth) so the read app stays read-only.
    registration_enabled: bool = False
    registration_client_id: str = ""
    registration_client_certificate_pem: SecretStr = SecretStr("")
    # Local convenience: path to the PEM file instead of the PEM text (ignored if the PEM is set).
    registration_client_certificate_file: str = ""
    registration_catalog_site_url: str = ""  # every learner gets read access here
    registration_sites: CsvList = Field(default_factory=list)  # further sites (e.g. course sites)
    registration_invite_redirect_url: str = ""
    registration_send_invitation_email: bool = True
    registration_role: str = "Registration.Manage"  # app role callers need for these tools
    registration_blocked_email_domains: CsvList = Field(default_factory=list)  # never invited

    # List write tools: create/update/delete items in the lists of specific sites. Off by default.
    # Use the same write app (MCPSP_REGISTRATION_CLIENT_ID + certificate), which needs a Sites.Selected
    # "write" grant on each of these sites (register-write-app.ps1 -ListSiteUrls).
    list_write_enabled: bool = False
    list_write_sites: CsvList = Field(default_factory=list)
    list_write_role: str = "Lists.Write"  # app role callers need for these tools
    # Records schema (the funnel's lists.json): only its lists/columns/value types may be written.
    # A file path, or the name of a schema bundled with the server (academy-records-schema.json).
    # Empty: any column internal name is accepted.
    list_write_schema_path: str = ""
    # Lists whose items may be deleted. Empty (the default): no deletes at all.
    list_write_deletable_lists: CsvList = Field(default_factory=list)
    max_page_size: int = Field(default=200, ge=1, le=999)

    @field_validator(
        "allowed_email_domains",
        "allowed_tenant_ids",
        "allowed_client_app_ids",
        "allowed_origins",
        "allowed_hosts",
        "registration_sites",
        "registration_blocked_email_domains",
        "list_write_sites",
        "list_write_deletable_lists",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("allowed_email_domains", "allowed_hosts", "registration_blocked_email_domains")
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return [item.lower().lstrip("@") for item in value]

    @field_validator("allowed_origins")
    @classmethod
    def _normalise_origins(cls, value: list[str]) -> list[str]:
        return [item.lower().rstrip("/") for item in value]

    @model_validator(mode="after")
    def _validate(self) -> Settings:
        problems: list[str] = []

        if self.backend is Backend.GRAPH:
            for name in ("tenant_id", "graph_client_id"):
                if not getattr(self, name):
                    problems.append(f"MCPSP_{name.upper()} is required when MCPSP_BACKEND=graph")
            if not self.graph_client_secret.get_secret_value():
                problems.append("MCPSP_GRAPH_CLIENT_SECRET is required when MCPSP_BACKEND=graph")

        if self.auth_mode is AuthMode.ENTRA:
            if not self.auth_audience:
                problems.append("MCPSP_AUTH_AUDIENCE is required when MCPSP_AUTH_MODE=entra")
            if not self.effective_allowed_tenant_ids:
                problems.append(
                    "MCPSP_ALLOWED_TENANT_IDS or MCPSP_TENANT_ID is required when MCPSP_AUTH_MODE=entra"
                )

        if self.environment is Environment.PRODUCTION:
            if self.backend is not Backend.GRAPH:
                problems.append("production requires MCPSP_BACKEND=graph (the fake backend is for dev/test)")
            if self.auth_mode is not AuthMode.ENTRA:
                problems.append("production requires MCPSP_AUTH_MODE=entra")
            if not self.allowed_email_domains and not self.allowed_client_app_ids:
                problems.append(
                    "production requires MCPSP_ALLOWED_EMAIL_DOMAINS (and/or MCPSP_ALLOWED_CLIENT_APP_IDS)"
                )
            if any(origin == "*" for origin in self.allowed_origins):
                problems.append("production does not allow a bare '*' in MCPSP_ALLOWED_ORIGINS")

        if (
            self.registration_client_certificate_file
            and not self.registration_client_certificate_pem.get_secret_value()
        ):
            try:
                pem = Path(self.registration_client_certificate_file).read_text(encoding="utf-8")
            except OSError:
                problems.append("MCPSP_REGISTRATION_CLIENT_CERTIFICATE_FILE cannot be read")
            else:
                self.registration_client_certificate_pem = SecretStr(pem)

        if self.registration_enabled:
            if not self.registration_catalog_site_url:
                problems.append(
                    "MCPSP_REGISTRATION_CATALOG_SITE_URL is required when registration is enabled"
                )
            for site in self.registration_managed_sites:
                if not _SHAREPOINT_SITE.match(site):
                    problems.append(
                        f"registration site must be https://<tenant>.sharepoint.com/sites/<name>: {site}"
                    )
            if self.registration_invite_redirect_url and not self.registration_invite_redirect_url.startswith(
                "https://"
            ):
                problems.append("MCPSP_REGISTRATION_INVITE_REDIRECT_URL must be https")
            if not self.registration_role:
                problems.append("MCPSP_REGISTRATION_ROLE must not be empty")
            if self.backend is Backend.GRAPH:
                if not self.registration_client_id:
                    problems.append("MCPSP_REGISTRATION_CLIENT_ID is required when registration is enabled")
                if "BEGIN" not in self.registration_client_certificate_pem.get_secret_value():
                    problems.append(
                        "MCPSP_REGISTRATION_CLIENT_CERTIFICATE_PEM must hold the PEM key + certificate"
                    )
                if self.registration_client_id and self.registration_client_id == self.graph_client_id:
                    problems.append("the registration (write) app must not be the read app")

        if self.list_write_enabled:
            if not self.list_write_sites:
                problems.append("MCPSP_LIST_WRITE_SITES is required when list writes are enabled")
            for site in self.list_write_sites:
                if not _SHAREPOINT_SITE.match(site.rstrip("/")):
                    problems.append(
                        f"list write site must be https://<tenant>.sharepoint.com/sites/<name>: {site}"
                    )
            if not self.list_write_role:
                problems.append("MCPSP_LIST_WRITE_ROLE must not be empty")
            if self.list_write_schema_path:
                try:
                    schema = self.list_write_schema
                except ValueError as exc:
                    problems.append(f"MCPSP_LIST_WRITE_SCHEMA_PATH: {exc}")
                else:
                    for name in self.list_write_deletable_lists:
                        if schema is not None and name.lower() not in schema.lists:
                            problems.append(
                                f"MCPSP_LIST_WRITE_DELETABLE_LISTS: '{name}' is not in the records schema"
                            )
            if self.backend is Backend.GRAPH:
                if not self.registration_client_id:
                    problems.append(
                        "MCPSP_REGISTRATION_CLIENT_ID (the write app) is required for list writes"
                    )
                if "BEGIN" not in self.registration_client_certificate_pem.get_secret_value():
                    problems.append(
                        "the write app certificate (MCPSP_REGISTRATION_CLIENT_CERTIFICATE_PEM or _FILE) "
                        "is required when list writes are enabled"
                    )
                if self.registration_client_id and self.registration_client_id == self.graph_client_id:
                    problems.append("the write app must not be the read app")

        if problems:
            raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(problems))
        return self

    @cached_property
    def effective_allowed_tenant_ids(self) -> list[str]:
        ids = self.allowed_tenant_ids or ([self.tenant_id] if self.tenant_id else [])
        return [i.lower() for i in ids]

    @property
    def registration_managed_sites(self) -> list[str]:
        """Catalog site first, then the others; normalised and de-duplicated."""
        sites = [self.registration_catalog_site_url, *self.registration_sites]
        out: list[str] = []
        for site in sites:
            site = site.strip().rstrip("/")
            if site and site.lower() not in {s.lower() for s in out}:
                out.append(site)
        return out

    @property
    def list_write_site_urls(self) -> list[str]:
        out: list[str] = []
        for site in self.list_write_sites:
            site = site.strip().rstrip("/")
            if site and site.lower() not in {s.lower() for s in out}:
                out.append(site)
        return out

    @cached_property
    def list_write_schema(self) -> RecordsSchema | None:
        if not self.list_write_schema_path:
            return None
        from .services.records_schema import RecordsSchema

        return RecordsSchema.load(self.list_write_schema_path)

    @property
    def registration_redirect_url(self) -> str:
        return (
            self.registration_invite_redirect_url
            or self.registration_catalog_site_url.rstrip("/")
            or "https://myapps.microsoft.com"
        )

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    def public_summary(self) -> dict[str, object]:
        """Non-secret view of the config, safe to show on the test console."""
        return {
            "environment": self.environment.value,
            "backend": self.backend.value,
            "auth_mode": self.auth_mode.value,
            "allowed_email_domains": self.allowed_email_domains,
            "allowed_origins": self.allowed_origins,
            "allowed_hosts": self.allowed_hosts,
            "mcp_path": self.mcp_path,
            "auth_audience": self.auth_audience,
            "auth_scope": self.auth_scope,
            "registration_enabled": self.registration_enabled,
            "registration_sites": self.registration_managed_sites if self.registration_enabled else [],
            "registration_role": self.registration_role,
            "list_write_enabled": self.list_write_enabled,
            "list_write_sites": self.list_write_site_urls if self.list_write_enabled else [],
            "list_write_role": self.list_write_role,
            "list_write_schema_version": (
                self.list_write_schema.version
                if self.list_write_enabled and self.list_write_schema_path
                else None
            ),
            "list_write_deletable_lists": self.list_write_deletable_lists if self.list_write_enabled else [],
        }
