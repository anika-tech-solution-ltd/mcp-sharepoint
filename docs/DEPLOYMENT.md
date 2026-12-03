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

## First deployment to a new project: checklist

1. **Create the project** in the Google Cloud console and **link billing**. Put its id in
   `PROJECT_ID` in `scripts/gcp/config.env`. The `SECRET_*` lines there are secret *names*;
   `setup.sh` refuses anything that looks like a value.
2. `gcloud auth login`, then from Git Bash: `scripts/gcp/setup.sh`. It enables the APIs, creates the
   runtime service account, grants the build service account `roles/run.builder`, asks for the
   read app's client id and secret (typed, hidden), and stores
   `scripts/entra/registration-cert.pem`. Then delete that PEM file (keep a copy offline if you
   want to run `check-*` commands locally).
3. `scripts/gcp/deploy.sh`. The first build takes a few minutes and creates the
   `cloud-run-source-deploy` Artifact Registry repository. It prints the service URL.
   - Build permission error → grant `roles/run.builder` to `<project-number>-compute@developer.gserviceaccount.com`
     and re-run.
   - `allUsers` refused by an organisation policy → see "Why `--allow-unauthenticated`?" below.
4. Check: `https://<url>/health` answers (not `/healthz`: Cloud Run reserves paths ending in `z`) `{"status":"ok"}`; `/mcp` without a token answers 401.
5. Token for testing (browser sign-in as a staff user that holds the roles; needs the
   `http://localhost` redirect URI from docs/ENTRA_SETUP.md section 6):
   `python scripts/get_token.py --tenant <tenant-id> --client-id <MCP app client id> --scope api://<MCP app client id>/access_as_user --out token.txt`.
   Tokens last about an hour.
6. `scripts/smoke-test.sh https://<url> token.txt`, then the console (`/console/`, paste the token
   on Overview): read tools, list writes on `IdempotencyClaims` (create, update with etag, delete),
   `registration_find_guest`. Only then `registration_onboard_learner` with a personal address (it
   sends a real invitation email).
7. Hand the URL to the conversion funnel project; add its backend's client id to
   `ALLOWED_CLIENT_APP_IDS` and redeploy.
8. Later: set `ENABLE_CONSOLE=false` and redeploy; onboarding job (`onboarding-setup.sh`,
   `onboarding-deploy.sh`) once the Shopify settings in `config.env` are filled in.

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
| `MCPSP_REGISTRATION_*` | Guest registration tools and the write app; see [REGISTRATION.md](REGISTRATION.md) |
| `MCPSP_REGISTRATION_CLIENT_CERTIFICATE_PEM` | **From Secret Manager.** The write app's key + certificate (registration and list writes) |
| `MCPSP_LIST_WRITE_ENABLED` / `_SITES` | List write tools and the only sites they may write to |
| `MCPSP_LIST_WRITE_SCHEMA_PATH` | Records schema limiting lists, columns and value types (`academy-records-schema.json`, bundled) |
| `MCPSP_LIST_WRITE_DELETABLE_LISTS` | Lists whose items may be deleted; empty = none. See [TOOLS.md](TOOLS.md) |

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
