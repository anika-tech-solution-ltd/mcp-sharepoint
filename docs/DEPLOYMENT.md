# Deploying to Google Cloud Run

```
 MCP client ──HTTPS──▶ Cloud Run: mcp-sharepoint ──▶ Microsoft Graph ──▶ SharePoint Online
 (Entra token)          │  env vars from Secret Manager:
                        │    MCPSP_GRAPH_CLIENT_ID, MCPSP_GRAPH_CLIENT_SECRET
                        └─ runtime service account: secretAccessor on those 2 secrets only
```

## Prerequisites

- Entra app registration done — see [ENTRA_SETUP.md](ENTRA_SETUP.md)
- `gcloud` CLI authenticated (`gcloud auth login`) with Owner/Editor on the project
  (or: Cloud Run Admin, Secret Manager Admin, Service Account Admin, Cloud Build Editor)
- Run the scripts from Git Bash, WSL or Cloud Shell

## First deployment

```bash
cp scripts/gcp/config.env.example scripts/gcp/config.env   # fill in project, tenant, domains
scripts/gcp/setup.sh     # APIs, service account, secrets (prompts for client id + secret)
scripts/gcp/deploy.sh    # build + deploy; prints the MCP endpoint URL
```

Then smoke test it:

```bash
python scripts/get_token.py --tenant <tenant> --client-id <client-id> \
  --scope api://<client-id>/access_as_user --out token.txt
scripts/smoke-test.sh https://<service-url> token.txt
```

…or open `https://<service-url>/console/`, paste the token on **Overview**, and run **Smoke tests**.

## Configuration reference

| Variable | Purpose |
|---|---|
| `MCPSP_ENVIRONMENT` | `production` enforces safe settings at startup (set by the image) |
| `MCPSP_BACKEND` | `graph` (real) or `fake` (sample data; refused in production) |
| `MCPSP_TENANT_ID` | Entra tenant id |
| `MCPSP_GRAPH_CLIENT_ID` / `_SECRET` | **From Secret Manager.** App-only Graph credentials |
| `MCPSP_AUTH_MODE` | `entra` (production) or `none` (local only) |
| `MCPSP_AUTH_AUDIENCE` / `_SCOPE` | The API clients must request a token for |
| `MCPSP_ALLOWED_EMAIL_DOMAINS` | **Domain restriction.** Comma-separated; `*.example.com` for subdomains |
| `MCPSP_ALLOWED_TENANT_IDS` | Defaults to `MCPSP_TENANT_ID` |
| `MCPSP_ALLOWED_CLIENT_APP_IDS` | App-only callers (automation) |
| `MCPSP_ALLOWED_ORIGINS` | Browser origins allowed to call `/mcp` (e.g. `https://claude.ai`) |
| `MCPSP_ALLOWED_HOSTS` | Host header allowlist (set automatically by `deploy.sh`) |
| `MCPSP_PUBLIC_BASE_URL` | Public URL; used in OAuth metadata and auto-added to allowed origins |
| `MCPSP_ENABLE_CONSOLE` | Serve the test console at `/console/` |

## Why `--allow-unauthenticated`?

Cloud Run's built-in IAM only accepts Google-issued identity tokens. MCP clients (Claude, agents)
present **Entra ID** tokens, so the service is publicly reachable and **every request is
authenticated by the application** (Entra signature, audience, tenant, email domain, origin).
Unauthenticated requests receive 401 before any SharePoint call is made.

If your organisation policy forbids `allUsers` invokers (Domain Restricted Sharing), either add an
exception for this service or front it with an external HTTPS load balancer + Cloud Armor
(an IP/geo allowlist there adds a further network-level restriction).

## Custom domain

Set `PUBLIC_BASE_URL=https://mcp.anikatechsolution.co.uk` in `config.env`, map the domain
(`gcloud beta run domain-mappings create` or a load balancer), and redeploy.

## Secret rotation

```bash
scripts/gcp/setup.sh --rotate   # adds new versions of both secrets
scripts/gcp/deploy.sh           # new revision picks up :latest
```

## Logs

Structured JSON in Cloud Logging. Useful filters:

```
jsonPayload.event="tool_call"                      # audit trail of every tool call
jsonPayload.logger="mcp_sharepoint.security"       # rejected tokens / origins / hosts
```

## Connecting clients

**Claude Code** (bearer token you obtained with `get_token.py`):

```bash
claude mcp add --transport http sharepoint https://<service-url>/mcp \
  --header "Authorization: Bearer $(cat token.txt)"
```

**claude.ai / Claude Desktop custom connector** — the server publishes OAuth protected-resource
metadata pointing at Entra ID. End-to-end OAuth sign-in from these clients against Entra is a
Phase 1 validation item (Entra does not support dynamic client registration, so the connector's
client id/secret must be configured manually). Track in the project board before relying on it.
