# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

## [Unreleased] — 0.1.0 MVP

### Added
- List writes for the conversion funnel's records:
  - `ListItem.etag` on every read and write result. `sharepoint_update_item` requires `etag`
    (sent as `If-Match`); `sharepoint_delete_item` takes an optional one. A stale etag is
    `preconditionFailed` (412).
  - A duplicate in a unique column is `conflict` (409; SharePoint answers 400, verified live) and is
    never retried. Persistent throttling is `throttled` (429).
  - Records schema: `MCPSP_LIST_WRITE_SCHEMA_PATH` (the funnel's `lists.json`, bundled as
    `academy-records-schema.json`) limits writes to its lists, columns and value types, before any
    Graph call. SharePoint's own 400s on writes no longer echo values.
  - Deletes only in `MCPSP_LIST_WRITE_DELETABLE_LISTS` (default: none), else `forbidden`.
  - Read tools: no "non-indexed queries" header on the list write sites, so a filter on a
    non-indexed column fails there.
  - Fake backend: writes are visible to the read tools; unique columns, etags, `and` filters.
  - `check-list-write --list <title>` runs the full smoke test.
- List write tools (off unless `MCPSP_LIST_WRITE_ENABLED=true`): `sharepoint_create_item`,
  `sharepoint_update_item`, `sharepoint_delete_item`, on the sites in `MCPSP_LIST_WRITE_SITES` only.
  Callers need the `Lists.Write` app role. Writes use the write app (Sites.Selected "write" grant via
  `register-write-app.ps1 -ListSiteUrls`). A create is never retried after a server error, so a
  retry cannot duplicate an item. The audit log records column names, not values.
  `mcp-sharepoint check-list-write --list <title>` creates and deletes a test item. See docs/TOOLS.md.
- Registration tools (off unless `MCPSP_REGISTRATION_ENABLED=true`): `registration_find_guest`,
  `registration_invite_guest`, `registration_onboard_learner`, `registration_grant_site_access`,
  `registration_revoke_site_access`. Guests only, read access only, managed sites only,
  idempotent. Callers need the `Registration.Manage` app role. Writes go through a separate
  Entra app with certificate auth. `mcp-sharepoint check-registration` tests it read-only.
- Entra scripts: `register-write-app.ps1` (write app, Guest Inviter role, per-site full control),
  `configure-tenant.ps1` (guest and sharing settings, security defaults; plan/confirm/verify),
  `register-app.ps1 -AppId` adopts a portal-created app, adds roles and removes extra permissions.
  See docs/REGISTRATION.md.

### Fixed
- `check-registration` reported staff emails as FAIL; it now looks them up and reports the
  registration rule as INFO. Tests no longer read the developer's `.env`.
- `scripts/update-snapshots` had no effect: the test isolation fixture cleared its flag.

### Added (earlier in this release)
- Guest onboarding worker (`mcp-sharepoint onboard run`): polls Shopify for customers with a
  verified email and mobile, invites them as Entra guests and adds them to the CourseCatalog
  Visitors group; stateless and idempotent (Shopify tags record outcomes). Runs as a scheduled
  Cloud Run job with its own Entra app (certificate auth, Sites.Selected on one site).
  Regression scenarios in `tests/regression/scenarios/onboarding/`. See docs/ONBOARDING.md.
- MCP server over Streamable HTTP (stateless) with five read-only tools:
  `sharepoint_list_sites`, `sharepoint_get_site`, `sharepoint_list_lists`,
  `sharepoint_list_items`, `sharepoint_get_item`.
- Microsoft Graph client: MSAL app-only auth, retries with `Retry-After`, standard error payloads,
  validated pagination.
- Domain restrictions: Entra ID token validation (tenant, audience, scope/app role) with an
  email-domain allowlist; Origin and Host allowlists with wildcard subdomains.
- Audit log of every tool call (caller, arguments, outcome, duration) as structured JSON.
- Test console at `/console/` (overview, tool explorer, smoke tests).
- Fake SharePoint backend for local development and the regression pack.
- Regression pack: tool contract snapshot, security matrix, data-driven scenarios.
- Google Cloud Run deployment with Secret Manager; Dockerfile; CI on GitHub Actions.
