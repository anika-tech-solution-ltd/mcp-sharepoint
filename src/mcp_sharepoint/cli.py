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


onboard_app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Guest onboarding: Shopify registrations -> Entra guests.",
)
app.add_typer(onboard_app, name="onboard")


def _load_onboarding():
    from .onboarding import OnboardingSettings

    try:
        return OnboardingSettings()
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc


@onboard_app.command("run")
def onboard_run(
    dry_run: bool = typer.Option(False, "--dry-run", help="Decide and report, change nothing."),
) -> None:
    """One onboarding pass (what the Cloud Run job executes). Exit code 1 if anything must be retried."""
    import anyio

    from .onboarding import build_worker

    settings = _load_onboarding()
    setup_logging(settings.log_level, json_logs=settings.environment.value == "production")

    async def _run():
        async with build_worker(settings) as worker:
            return await worker.run(dry_run=dry_run or None)

    summary = anyio.run(_run)
    typer.echo(json.dumps(summary.as_dict(), indent=2))
    if not summary.ok:
        raise typer.Exit(code=1)


@onboard_app.command("check-config")
def onboard_check_config() -> None:
    """Validate the onboarding configuration and print the non-secret summary."""
    settings = _load_onboarding()
    typer.echo(json.dumps(settings.public_summary(), indent=2))
    typer.secho("Onboarding configuration OK", fg=typer.colors.GREEN)


@app.command("check-registration")
def check_registration(
    email: str = typer.Option("nobody@example.com", help="Email to look up (read-only)."),
) -> None:
    """Read-only check of the registration (write) app: certificate, Graph lookup, site access."""
    import anyio

    from .graph import GraphError
    from .registration import build_registration_service
    from .registration.directory import SharePointSiteAccess

    settings = _load()
    if not settings.registration_enabled:
        typer.secho(
            "Set MCPSP_REGISTRATION_ENABLED=true and the MCPSP_REGISTRATION_* values", fg="red", err=True
        )
        raise typer.Exit(code=2)

    async def _run() -> int:
        service = build_registration_service(settings)
        failed = 0
        try:
            try:
                # Raw lookup: tests the certificate and Graph rights whatever the email's domain.
                user = await service.directory.find_user_by_email(email.strip().lower())
                detail = f"{user.user_type} ({user.invitation_state or 'n/a'})" if user else "not found"
                typer.secho(f"PASS  Graph: certificate token + user lookup for {email}: {detail}", fg="green")
            except Exception as exc:  # report and continue
                failed += 1
                typer.secho(f"FAIL  Graph: {exc}", fg="red")
            else:
                # What the registration tools would do with this email (not a failure of the app).
                refusal = None
                try:
                    service.check_email(email)
                except GraphError as exc:
                    refusal = str(exc)
                if refusal is None and user is not None and not user.is_guest:
                    refusal = "member (staff) account; registration tools only manage guests"
                if refusal:
                    typer.secho(f"INFO  Registration tools would refuse {email}: {refusal}", fg="yellow")
                else:
                    typer.secho(f"INFO  Registration tools would accept {email}", fg="cyan")
            for site in service.managed_sites:
                try:
                    access = service.site_access
                    if isinstance(access, SharePointSiteAccess):
                        title = await access.visitor_group(site)
                    else:
                        title = "(fake backend)"
                    typer.secho(f"PASS  SharePoint {site}: Visitors group '{title}'", fg="green")
                except Exception as exc:
                    failed += 1
                    typer.secho(f"FAIL  SharePoint {site}: {exc}", fg="red")
        finally:
            await service.aclose()
        return failed

    if anyio.run(_run):
        raise typer.Exit(code=1)
    typer.secho("Registration app OK (invitations are not tested: they would send an email).", fg="green")


@app.command("check-list-write")
def check_list_write(
    list_name: str = typer.Option(
        "", "--list", help="Create and then delete a test item in this list (proves write access)."
    ),
    title: str = typer.Option("MCP write check", help="Title of the test item."),
) -> None:
    """Check the write app on each list-write site: site reachable, lists visible, optional write test."""
    from datetime import UTC, datetime

    import anyio

    from .services.list_write import build_list_write_service

    settings = _load()
    if not settings.list_write_enabled:
        typer.secho("Set MCPSP_LIST_WRITE_ENABLED=true and MCPSP_LIST_WRITE_SITES", fg="red", err=True)
        raise typer.Exit(code=2)

    async def _run() -> int:
        service = build_list_write_service(settings)
        failed = 0
        try:
            for site in service.sites:
                try:
                    names = await service.store.list_names(site)  # type: ignore[attr-defined]
                    if not names:
                        # Graph answers an app without a site grant with an empty collection, not 403.
                        failed += 1
                        typer.secho(
                            f"FAIL  {site}: no lists visible - the write app has no grant on this site yet "
                            "(register-write-app.ps1 -ListSiteUrls), or the site has no lists",
                            fg="red",
                        )
                        continue
                    typer.secho(f"PASS  {site}: {len(names)} list(s): {', '.join(names)}", fg="green")
                except Exception as exc:
                    failed += 1
                    typer.secho(f"FAIL  {site}: {exc}", fg="red")
                    continue
                if not list_name:
                    continue
                stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
                try:
                    item = await service.create_item(site, list_name, {"Title": f"{title} {stamp}"})
                    typer.secho(f"PASS  {site}: created item {item.id} in '{list_name}'", fg="green")
                except Exception as exc:
                    failed += 1
                    typer.secho(f"FAIL  {site}: create in '{list_name}': {exc}", fg="red")
                    continue
                try:
                    gone = await service.delete_item(site, list_name, item.id)
                    if gone.deleted:
                        typer.secho(f"PASS  {site}: deleted test item {item.id}", fg="green")
                    else:
                        typer.secho(f"WARN  {site}: item {item.id} was already gone", fg="yellow")
                except Exception as exc:
                    failed += 1
                    typer.secho(
                        f"FAIL  {site}: delete item {item.id} in '{list_name}' (remove it by hand): {exc}",
                        fg="red",
                    )
        finally:
            await service.aclose()
        return failed

    if anyio.run(_run):
        raise typer.Exit(code=1)
    typer.secho(
        "List write app OK" + ("" if list_name else " (no write test: pass --list <title> to create+delete)"),
        fg="green",
    )


@app.command()
def version() -> None:
    typer.echo(__version__)


if __name__ == "__main__":
    app()
