"""Runtime configuration.

All settings come from environment variables prefixed ``MCPSP_`` (or a local ``.env`` file).
On Google Cloud Run, secret values (Graph client id / secret) are injected as environment
variables from Secret Manager, so the application never talks to the vault directly.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cached_property
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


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
    max_page_size: int = Field(default=200, ge=1, le=999)

    @field_validator(
        "allowed_email_domains",
        "allowed_tenant_ids",
        "allowed_client_app_ids",
        "allowed_origins",
        "allowed_hosts",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("allowed_email_domains", "allowed_hosts")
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

        if problems:
            raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(problems))
        return self

    @cached_property
    def effective_allowed_tenant_ids(self) -> list[str]:
        ids = self.allowed_tenant_ids or ([self.tenant_id] if self.tenant_id else [])
        return [i.lower() for i in ids]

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
        }
