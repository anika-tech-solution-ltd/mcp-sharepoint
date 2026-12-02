# mcp-sharepoint

> **Model Context Protocol server exposing SharePoint Online and Microsoft Graph to Claude and other MCP clients.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Status: MVP in development](https://img.shields.io/badge/Status-MVP%20in%20development-yellow.svg)](#project-status)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-green.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/Protocol-MCP-purple.svg)](https://modelcontextprotocol.io/)

---

## Why this exists

Claude and other LLM clients can reason about SharePoint, but they can't *act* on SharePoint without a bridge. Writing one-off integrations for every Claude project is wasteful and fragile. The **Model Context Protocol (MCP)**, an open standard from Anthropic, solves this cleanly — servers expose capabilities as tools and resources; clients consume them without bespoke glue.

SharePoint is one of the most widely deployed enterprise content platforms in the world, running in virtually every Microsoft 365 tenant. Yet at the time of writing, high-quality MCP servers for SharePoint are scarce. This project fills that gap.

`mcp-sharepoint` is a production-oriented MCP server that exposes SharePoint Online operations (and relevant Microsoft Graph endpoints) as MCP tools — so any MCP client, including Claude Desktop, Claude Code, agent frameworks and custom LLM applications, can list sites, query lists, read and write items, manage documents, inspect permissions, and run tenant-level operations without writing custom API code.

## What it exposes

**Available now** (full reference: [docs/TOOLS.md](docs/TOOLS.md)): the five read tools below, the
list write tools `sharepoint_create_item` / `_update_item` / `_delete_item` (role `Lists.Write`,
configured sites only) and the `registration_*` guest tools (role `Registration.Manage`).

Planned MCP tools, grouped by capability:

**Discovery and query**
- `sharepoint_list_sites` — enumerate sites accessible to the authenticated principal
- `sharepoint_get_site` — site metadata, template, last activity
- `sharepoint_list_lists` — enumerate lists/libraries in a site
- `sharepoint_list_items` — query a list with filters, order, pagination
- `sharepoint_get_item` — read a single item with metadata
- `sharepoint_search` — KQL-based cross-tenant search

**Content operations**
- `sharepoint_create_item` — add a list item
- `sharepoint_update_item` — update item fields
- `sharepoint_delete_item` — delete an item (soft-delete; recoverable)
- `sharepoint_download_file` — stream a document from a library
- `sharepoint_upload_file` — upload a document with metadata
- `sharepoint_get_versions` — list document version history

**Metadata, taxonomy, content types**
- `sharepoint_list_content_types` — enumerate content types in a site
- `sharepoint_list_term_sets` — enumerate managed metadata term sets
- `sharepoint_get_terms` — list terms within a term set

**Governance**
- `sharepoint_list_permissions` — read item/site permission scopes
- `sharepoint_get_user` — Microsoft Graph user lookup
- `sharepoint_get_group` — Microsoft 365 group metadata

**Power user**
- `sharepoint_run_pnp` — execute a PnP PowerShell cmdlet with parameters (admin-scope; disabled by default)

Each tool returns structured JSON suitable for LLM consumption, with standardised error payloads and pagination tokens.

## Architecture

```
┌──────────────────────────────────────┐
│  MCP Client                          │
│  (Claude Desktop, Claude Code,       │
│   agent framework, custom app)       │
└──────────────────────────────────────┘
               │
               ▼  MCP protocol (Streamable HTTP, or stdio locally)
┌──────────────────────────────────────┐
│  mcp-sharepoint server (Python)      │
│  ─ MCP Python SDK                    │
│  ─ Tool handlers                     │
│  ─ Auth manager (MSAL)               │
│  ─ Request validation                │
│  ─ Rate limiting + retry             │
└──────────────────────────────────────┘
               │
               ▼  Microsoft Graph REST API
┌──────────────────────────────────────┐
│  SharePoint Online (via Graph)       │
│  Microsoft 365 tenant                │
└──────────────────────────────────────┘
```

## Authentication

Supports both common Azure AD app registration patterns:

- **Delegated permissions** — user signs in; server acts on behalf of user; respects user permissions
- **Application permissions** — server uses client credentials; acts as itself; needs admin consent

Auth implementation uses **MSAL for Python**.

**v0.1 (hosted MVP)** uses *application permissions* for Graph (credentials in Google Secret Manager,
ideally scoped with `Sites.Selected`) and requires every MCP client to present a **Microsoft Entra ID
token** for the server's own API. Only users whose sign-in domain is on the allowlist (and approved
automation apps) are accepted. See [docs/ENTRA_SETUP.md](docs/ENTRA_SETUP.md).

## Technology stack

- **Python 3.11+**
- **MCP Python SDK** — official Anthropic SDK
- **MSAL (Microsoft Authentication Library)** — Azure AD token acquisition
- **httpx** — async HTTP client for Microsoft Graph calls
- **Pydantic** — request/response validation
- **Typer** — CLI for local server management
- **pytest** — test framework
- **GitHub Actions** — CI/CD

## Project status

**Current phase**: Phase 1 — v0.1 MVP in development. Implemented so far:

| Tool | Status |
|---|---|
| `sharepoint_list_sites` | ✅ MVP |
| `sharepoint_get_site` | ✅ MVP |
| `sharepoint_list_lists` | ✅ MVP |
| `sharepoint_list_items` | ✅ MVP (filter, order, column selection, pagination) |
| `sharepoint_get_item` | ✅ MVP |
| `registration_*` (5 tools: find, invite, onboard, grant, revoke; opt-in) | ✅ see [docs/REGISTRATION.md](docs/REGISTRATION.md) |
| everything else listed above | planned |

### Roadmap

| Phase | Period | Deliverable |
|---|---|---|
| **Phase 0** | Nov–Dec 2026 | Design specification, this README |
| **Phase 1** | Jan 2027 | v0.1 — auth, discovery and read-only tools |
| **Phase 2** | Feb 2027 | v0.2 — write operations (items, files), content types |
| **Phase 3** | Mar 2027 | v0.3 — taxonomy, permissions, search |
| **Phase 4** | Q2 2027 | v1.0 — production-ready, hardened, documented |
| **Phase 5** | Q3 2027 onward | Advanced features — streaming, bulk operations, webhook subscriptions |

### Use cases

- **Claude Desktop grounding** — let Claude answer "what's in our SharePoint intranet about X?" against live content
- **Agent orchestration** — Claude agents that create sites, provision libraries, manage content
- **Migration agent backend** — consumed by the [`migration-agent`](https://github.com/anika-tech-solution-ltd/migration-agent) repository as its SharePoint target adapter
- **Automation workflows** — Claude Code scripts that drive SharePoint operations as part of larger pipelines
- **Custom LLM applications** — enterprise apps built on any model that speaks MCP

## Getting started

### Run locally in two minutes (no tenant needed)

```powershell
git clone https://github.com/anika-tech-solution-ltd/mcp-sharepoint
cd mcp-sharepoint
.\scripts\dev.ps1          # or: scripts/dev.sh
```

This starts the server with a built-in **fake SharePoint** (sample sites, lists and items) and serves
the **test console** at http://127.0.0.1:8080/console/ — open it to explore tools and run smoke tests.
The MCP endpoint is `http://127.0.0.1:8080/mcp`.

Against a real tenant, copy `.env.example` to `.env`, set `MCPSP_BACKEND=graph` and the Graph
credentials, and follow [docs/ENTRA_SETUP.md](docs/ENTRA_SETUP.md).

### Deploy to Google Cloud Run

```bash
cp scripts/gcp/config.env.example scripts/gcp/config.env   # project, tenant, allowed domains
scripts/gcp/setup.sh    # APIs, service account, Secret Manager secrets
scripts/gcp/deploy.sh   # build + deploy, prints the MCP URL
```

Full guide: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

### Connect Claude Code

```bash
claude mcp add --transport http sharepoint https://<your-service>/mcp \
  --header "Authorization: Bearer $(cat token.txt)"
```

### Development

| | |
|---|---|
| Run all checks | `.\scripts\test.ps1` (lint, tests, 85% coverage gate, regression pack) |
| Regression pack | `.\scripts\regression.ps1` — see [docs/TESTING.md](docs/TESTING.md) |
| Add a tool | [docs/ADDING_A_TOOL.md](docs/ADDING_A_TOOL.md) |
| Architecture | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Guest registration tools, write app, tenant settings | [docs/REGISTRATION.md](docs/REGISTRATION.md) |
| Guest onboarding (Shopify → Entra) | [docs/ONBOARDING.md](docs/ONBOARDING.md) |

## Security considerations

- **Secrets in a vault** — the Graph client id/secret live in Google Secret Manager, mounted only into the Cloud Run service; only its dedicated service account can read them
- **Domain-restricted access** — every request needs a valid Entra ID token for this API from an allowed tenant, and the user's sign-in domain must be on the allowlist; browser requests must also come from an allowed origin (DNS-rebinding protection)
- **Token-leak guards** — the Graph token is never sent to any URL outside the Graph endpoint, including client-supplied pagination tokens
- **Least-privilege by default** — read-only tool subset exposed first; write tools require explicit opt-in configuration
- **Admin operations gated** — `sharepoint_run_pnp` and other power-user tools disabled by default; require explicit enablement with audit logging
- **Audit log** — every tool invocation logged (structured JSON in Cloud Logging) with timestamp, caller, parameters, result code and duration
- **Rate limiting** — built-in throttling respects Microsoft Graph service limits; prevents accidental tenant-level impact

Full security architecture document to follow before v1.0 release.

## Contributing

Contributions welcome once the implementation phase begins. Until then:

- **Tool suggestions** — open an issue if there's a SharePoint operation you need exposed
- **Auth pattern input** — tell us about enterprise auth scenarios (certificate auth, managed identity, workload identity federation) you need supported
- **Use case feedback** — share how you'd use `mcp-sharepoint` so we can prioritise the right operations

## Licence

This project is licensed under the **Apache License 2.0** — see [LICENSE](./LICENSE) for details.

## Maintainer

Built by **[Anika Tech Solution Ltd](https://github.com/anika-tech-solution-ltd)** — specialist Microsoft 365, SharePoint and Anthropic Claude consultancy.

Lead: **Arvind Gupta** — Principal Consultant. 15+ years enterprise SharePoint and M365 delivery. Microsoft Certified (AB-100,AI-103, AB-650, MS-900, PL-900).

**Website**: [anikatechsolution.co.uk](https://anikatechsolution.co.uk)

---

*Part of the Anika Tech Solution Ltd open-source toolkit for AI-powered enterprise content operations. See the [organisation profile](https://github.com/anika-tech-solution-ltd) for the full portfolio.*
