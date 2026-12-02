# Microsoft Entra ID setup

One app registration does two jobs:

| Job | How |
|---|---|
| **The server calls SharePoint** (outbound) | Application permissions on Microsoft Graph + a client secret (stored in Google Secret Manager) |
| **Clients call the server** (inbound) | The app *exposes an API* (`api://<client-id>/access_as_user`). Clients get a token for it; the server validates it and checks the user's email domain |

You can split these into two registrations later; the server only needs `MCPSP_GRAPH_CLIENT_ID` (outbound) and `MCPSP_AUTH_AUDIENCE` (inbound) to point at the right apps.

## 1. Register the app

Entra admin centre → **App registrations → New registration**

- Name: `mcp-sharepoint`
- Supported account types: **Accounts in this organizational directory only** (single tenant)
- Redirect URI: none for now

Note the **Application (client) ID** and **Directory (tenant) ID**.

## 2. Graph permissions (outbound)

**API permissions → Add → Microsoft Graph → Application permissions**

| Option | Permission | When |
|---|---|---|
| Recommended | `Sites.Selected` | Least privilege. Then grant read access per site (below). |
| Simple | `Sites.Read.All` | The server can read every site in the tenant. |

Then **Grant admin consent**.

With `Sites.Selected`, grant each site explicitly (PnP PowerShell, as a SharePoint admin):

```powershell
Grant-PnPAzureADAppSitePermission -AppId <client-id> -DisplayName "mcp-sharepoint" `
  -Site https://<tenant>.sharepoint.com/sites/<site> -Permissions Read
```

> Note: `sharepoint_list_sites` (Graph site search) only returns sites the app can access.
> With `Sites.Selected` it will list only the granted sites, which is usually what you want.

## 3. Client secret (outbound)

**Certificates & secrets → New client secret**. Copy the **value** straight into Secret Manager with
`scripts/gcp/setup.sh` (it prompts; nothing is written to disk). Set a calendar reminder before
expiry and rotate with `scripts/gcp/setup.sh --rotate`.

## 4. Expose the API (inbound)

**Expose an API**

1. Application ID URI → **Add** → accept `api://<client-id>` → this is `MCPSP_AUTH_AUDIENCE`.
2. **Add a scope**: name `access_as_user`, who can consent: *Admins and users*, display name
   "Access SharePoint MCP server". This is `MCPSP_AUTH_SCOPE`.

**Manifest**: set `"requestedAccessTokenVersion": 2` (older portals: `accessTokenAcceptedVersion`).
The server accepts v1 and v2 tokens, but v2 is cleaner.

### App role for automation (optional)

If services (e.g. the migration agent) will call the server with app-only tokens:

**App roles → Create app role**: display name `MCP Access`, allowed member types *Applications*,
value `MCP.Access` (= `MCPSP_AUTH_APP_ROLE`). Assign it to the calling app (its API permissions →
*My APIs* → mcp-sharepoint → Application permissions → MCP.Access → admin consent), then add that
app's client id to `MCPSP_ALLOWED_CLIENT_APP_IDS`.

## 5. Restrict who can sign in (recommended, defence in depth)

The server already rejects users outside `MCPSP_ALLOWED_EMAIL_DOMAINS`. Additionally:

**Enterprise applications → mcp-sharepoint → Properties → Assignment required = Yes**, then
**Users and groups → Add** the group allowed to use the MCP server. Users not assigned cannot
even obtain a token.

## 6. Getting a token for testing

`scripts/get_token.py` uses the device-code flow, which needs a *public client*:

**Authentication → Advanced settings → Allow public client flows = Yes**

```bash
python scripts/get_token.py --tenant <tenant-id> --client-id <client-id> \
    --scope api://<client-id>/access_as_user --out token.txt
```

Sign in with a user from an allowed domain. Paste the token into the test console's Overview
page, or use it with `scripts/smoke-test`.

## What the server checks on every request

1. Signature (RS256, tenant's published keys), expiry, `aud` = this API, `iss`/`tid` = allowed tenant
2. **User tokens**: `scp` contains `access_as_user` **and** the sign-in name's domain is in
   `MCPSP_ALLOWED_EMAIL_DOMAINS` (guest `#EXT#` UPNs never match)
3. **App tokens**: caller app id is in `MCPSP_ALLOWED_CLIENT_APP_IDS` **and** has role `MCP.Access`

Anything else → HTTP 401. The rejection reason is logged (never the token).
