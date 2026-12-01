# mcp-sharepoint

> **Model Context Protocol server exposing SharePoint Online and Microsoft Graph to Claude and other MCP clients.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Status: Design](https://img.shields.io/badge/Status-Design-orange.svg)](#project-status)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-green.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/Protocol-MCP-purple.svg)](https://modelcontextprotocol.io/)

---

## Why this exists

Claude and other LLM clients can reason about SharePoint, but they can't *act* on SharePoint without a bridge. Writing one-off integrations for every Claude project is wasteful and fragile. The **Model Context Protocol (MCP)**, an open standard from Anthropic, solves this cleanly — servers expose capabilities as tools and resources; clients consume them without bespoke glue.

SharePoint is one of the most widely deployed enterprise content platforms in the world, running in virtually every Microsoft 365 tenant. Yet at the time of writing, high-quality MCP servers for SharePoint are scarce. This project fills that gap.

`mcp-sharepoint` is a production-oriented MCP server that exposes SharePoint Online operations (and relevant Microsoft Graph endpoints) as MCP tools — so any MCP client, including Claude Desktop, Claude Code, agent frameworks and custom LLM applications, can list sites, query lists, read and write items, manage documents, inspect permissions, and run tenant-level operations without writing custom API code.

## What it exposes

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
               ▼  MCP protocol (stdio or SSE)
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

Auth implementation uses **MSAL for Python**. Token caching is local and encrypted at rest.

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

**Current phase**: Design. Implementation begins Q1 2027.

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

> **Note**: implementation has not yet started. Expected first release Q1 2027.

When available, installation will be:

```bash
pip install mcp-sharepoint
mcp-sharepoint --help
```

Or add to Claude Desktop's `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "sharepoint": {
      "command": "mcp-sharepoint",
      "args": ["--tenant", "contoso.onmicrosoft.com"]
    }
  }
}
```

Watch and star this repository to be notified when the first release lands.

## Security considerations

- **Credentials never leave the local machine** — tokens cached in OS keyring, never transmitted beyond Microsoft Graph endpoints
- **Least-privilege by default** — read-only tool subset exposed first; write tools require explicit opt-in configuration
- **Admin operations gated** — `sharepoint_run_pnp` and other power-user tools disabled by default; require explicit enablement with audit logging
- **Audit log** — every tool invocation logged locally with timestamp, caller, parameters and result code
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
