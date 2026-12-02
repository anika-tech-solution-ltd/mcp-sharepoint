# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

## [Unreleased] — 0.1.0 MVP

### Added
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
