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
        None,
        "--list",
        help="Run the write test on this list: create, duplicate (if it has a unique column), update "
        "with etag, stale etag, delete. The test item is removed. Without it: read-only.",
    ),
) -> None:
    """Check the write app per list-write site: lists visible, schema lists present, write test."""
    import uuid

    import anyio

    from .graph.errors import ConflictError, GraphError, PreconditionFailedError
    from .services.list_write import build_list_write_service

    settings = _load()
    if not settings.list_write_enabled:
        typer.secho("Set MCPSP_LIST_WRITE_ENABLED=true and MCPSP_LIST_WRITE_SITES", fg="red", err=True)
        raise typer.Exit(code=2)
    schema = settings.list_write_schema
    if schema is not None:
        typer.echo(f"Records schema {schema.version}: {len(schema.lists)} lists")

    def _ok(site: str, text: str) -> None:
        typer.secho(f"PASS  {site}: {text}", fg="green")

    def _test_fields(title: str) -> tuple[dict, str | None, str]:
        """Fields for the test item, the unique column (if any) and the column the update changes."""
        mark = f"mcp-check-{uuid.uuid4()}"
        if schema is None:
            return {"Title": mark}, None, "Title"
        spec = schema.list_spec(title)
        text_cols = [f for f in spec.fields.values() if f.type in {"Text", "Note"}]
        if not text_cols:
            raise ValueError(f"'{title}' has no text column to test with")
        fields: dict = {}
        for col in spec.fields.values():
            if col.required:
                if col.type not in {"Text", "Note"}:
                    raise ValueError(f"'{title}' needs {col.name} ({col.type}); test a list without it")
                fields[col.name] = mark
        unique = next((c.name for c in text_cols if c.unique), None)
        if unique:
            fields.setdefault(unique, mark)
        change = next((c.name for c in text_cols if not c.unique), None) or text_cols[0].name
        fields.setdefault(change, mark)
        return fields, unique, change

    async def _write_test(service, site: str) -> int:
        failed = 0
        try:
            fields, unique, change = _test_fields(list_name)
            item = await service.create_item(site, list_name, fields)
            _ok(site, f"created item {item.id} in '{list_name}' (etag {item.etag})")
        except (GraphError, ValueError) as exc:
            typer.secho(f"FAIL  {site}: create in '{list_name}': {exc}", fg="red")
            return 1
        try:
            if unique:
                try:
                    await service.create_item(site, list_name, fields)
                    failed += 1
                    typer.secho(f"FAIL  {site}: duplicate {unique} was accepted", fg="red")
                except ConflictError:
                    _ok(site, f"duplicate {unique} -> conflict")
            new_value = f"mcp-check-{uuid.uuid4()}"
            updated = await service.update_item(site, list_name, item.id, {change: new_value}, item.etag)
            _ok(site, f"updated {change} with etag (new etag {updated.etag})")
            try:
                await service.update_item(site, list_name, item.id, {change: new_value}, item.etag)
                failed += 1
                typer.secho(f"FAIL  {site}: update with a stale etag was accepted", fg="red")
            except PreconditionFailedError:
                _ok(site, "stale etag -> preconditionFailed")
        except GraphError as exc:
            failed += 1
            typer.secho(f"FAIL  {site}: {exc}", fg="red")
        finally:
            # Clean up through the store: the test list need not be in MCPSP_LIST_WRITE_DELETABLE_LISTS.
            title = schema.list_spec(list_name).title if schema else list_name
            from .services.identifiers import list_segment

            try:
                if await service.store.delete(site, list_segment(title), item.id):
                    _ok(site, f"deleted test item {item.id}")
                if not await service.store.delete(site, list_segment(title), item.id):
                    _ok(site, "delete again -> deleted=false")
            except GraphError as exc:
                failed += 1
                typer.secho(f"FAIL  {site}: delete item {item.id} (remove it by hand): {exc}", fg="red")
        return failed

    async def _run() -> int:
        service = build_list_write_service(settings)
        failed = 0
        try:
            for site in service.sites:
                try:
                    names = await service.store.list_names(site, include_hidden=True)  # type: ignore[attr-defined]
                except Exception as exc:
                    failed += 1
                    typer.secho(f"FAIL  {site}: {exc}", fg="red")
                    continue
                if not names:
                    # Graph answers an app without a site grant with an empty collection, not 403.
                    failed += 1
                    typer.secho(
                        f"FAIL  {site}: no lists visible - the write app has no grant on this site yet "
                        "(register-write-app.ps1 -ListSiteUrls), or the site has no lists",
                        fg="red",
                    )
                    continue
                _ok(site, f"{len(names)} list(s): {', '.join(names)}")
                if schema is not None:
                    present = {n.lower() for n in names}
                    missing = [s.title for s in schema.lists.values() if s.title.lower() not in present]
                    if missing:
                        failed += 1
                        typer.secho(f"FAIL  {site}: schema lists missing: {', '.join(missing)}", fg="red")
                    else:
                        _ok(site, "every schema list exists")
                if list_name:
                    failed += await _write_test(service, site)
        finally:
            await service.aclose()
        return failed

    if anyio.run(_run):
        raise typer.Exit(code=1)
    typer.secho(
        "List write app OK" + ("" if list_name else " (no write test: pass --list <title>)"),
        fg="green",
    )


@app.command()
def version() -> None:
    typer.echo(__version__)


if __name__ == "__main__":
    app()
