"""Command line entry point: ``mcp-sharepoint serve | check-config | stdio``."""

from __future__ import annotations

import json
import sys

import typer

from . import __version__
from .config import AuthMode, Settings
from .logging_config import setup_logging

app = typer.Typer(add_completion=False, help="SharePoint Online MCP server.", no_args_is_help=True)


def _load() -> Settings:
    try:
        return Settings()
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc


@app.command()
def serve(
    host: str | None = typer.Option(None, help="Bind address (default MCPSP_HOST)."),
    port: int | None = typer.Option(None, help="Port (default MCPSP_PORT, or $PORT on Cloud Run)."),
) -> None:
    """Run the Streamable HTTP server (what Cloud Run executes)."""
    import os

    import uvicorn

    from .server import create_app

    settings = _load()
    setup_logging(settings.log_level, json_logs=settings.is_production)
    uvicorn.run(
        create_app(settings),
        host=host or settings.host,
        port=port or int(os.environ.get("PORT", settings.port)),
        log_config=None,
        proxy_headers=True,
        forwarded_allow_ips="*",
        server_header=False,
    )


@app.command()
def stdio() -> None:
    """Run over stdio for local MCP clients (Claude Desktop / Claude Code). No inbound auth."""
    import anyio

    from .server import create_mcp_server
    from .services import build_service

    settings = _load()
    if settings.is_production:
        typer.secho("stdio transport is for local use only", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    setup_logging(settings.log_level)
    # stdout carries the protocol; logs must go to stderr.
    import logging

    for h in logging.getLogger().handlers:
        h.setStream(sys.stderr)  # type: ignore[attr-defined]
    mcp = create_mcp_server(settings.model_copy(update={"auth_mode": AuthMode.NONE}), build_service(settings))
    anyio.run(mcp.run_stdio_async)


@app.command("check-config")
def check_config() -> None:
    """Validate configuration and print the non-secret summary."""
    settings = _load()
    typer.echo(json.dumps(settings.public_summary(), indent=2))
    typer.secho("Configuration OK", fg=typer.colors.GREEN)


@app.command()
def version() -> None:
    typer.echo(__version__)


if __name__ == "__main__":
    app()
