# Architecture (v0.1 MVP)

```
MCP client (Claude Code, Claude, agents, test console)
   │  HTTPS  POST /mcp   Authorization: Bearer <Entra ID token>
   ▼
┌───────────────────────────── Cloud Run: mcp-sharepoint ─────────────────────────────┐
│ AllowlistMiddleware   Host allowlist · Origin allowlist (wildcard subdomains) · CORS  │
│ SecurityHeaders       nosniff · no-referrer · DENY framing · CSP on /console          │
│ ├─ /healthz           public liveness                                                  │
│ ├─ /console/          static test pages (optional)                                     │
│ ├─ /.well-known/oauth-protected-resource/mcp   → points clients at Entra ID            │
│ └─ /mcp               MCP Streamable HTTP (stateless, JSON responses)                  │
│      BearerAuth → EntraTokenVerifier (signature, aud, tenant, scope/role, email domain)│
│      MCPServer tools → run_tool (audit log, standard errors)                           │
│        → SharePointService ──┬─ GraphSharePointService → GraphClient (MSAL app-only,   │
│                              │     retries, Retry-After, nextLink validation)          │
│                              └─ FakeSharePointService (dev/test only)                  │
└────────────────────────────────────────────────────────────────────────────────────────┘
   │  HTTPS  client-credentials token (secret from Secret Manager)
   ▼
Microsoft Graph v1.0 → SharePoint Online
```

## Source layout

| Path | Responsibility |
|---|---|
| `config.py` | `MCPSP_*` settings; refuses unsafe production configs |
| `security/allowlist.py` | Origin / Host / email-domain pattern matching |
| `security/middleware.py` | ASGI enforcement of Origin/Host allowlists, CORS |
| `security/entra.py` | Entra ID access-token verification and authorisation |
| `graph/` | MSAL token provider, Graph HTTP client, error types |
| `services/` | SharePoint operations (Graph + fake), identifier validation |
| `models.py` | Tool result models (= output schemas) |
| `tools/` | MCP tool definitions |
| `audit.py` | Result/error shaping and the per-call audit record |
| `server.py` | Assembles MCP server + ASGI app |
| `cli.py` | `serve`, `stdio`, `check-config`, `version` |
| `web/static/` | Test console |

## Key decisions

| Decision | Why |
|---|---|
| **Streamable HTTP, stateless, JSON responses** | Remote hosting on Cloud Run with autoscaling; no sticky sessions; each request carries its own auth context for the audit log |
| **App-only Graph access** (client credentials) | Server can be called by automation as well as users; one credential in Secret Manager. Trade-off: the server sees what the *app* can see, not what the *user* can. Limit it with `Sites.Selected`. On-behalf-of (user-delegated) access is a candidate for a later phase |
| **Domain restriction in the app, not Cloud Run IAM** | MCP clients present Entra tokens, which Cloud Run IAM cannot validate |
| **Fail closed** | Empty allowlists reject; production refuses fake backend / no auth / no domains |
| **Opaque page tokens = Graph `@odata.nextLink`, validated** | Simple and exact, but a client-supplied URL must never receive our Graph token — strictly checked against the Graph base URL |
| **Fake backend in the package** | Lets the console, regression pack and local dev run without a tenant, with identical validation |
| **Python + official MCP SDK v2** | Per the project README; `MCPServer` gives typed tool schemas and OAuth RS metadata |
