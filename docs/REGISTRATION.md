# Guest registration (MCP tools, Entra apps and tenant settings)

The MCP server can register learners as Entra **guests** and manage their **read** access to
course sites. This page covers the tools, who may call them, the two Entra apps, the tenant
settings, and the exact order to set it all up.

## Tools

Registered only when `MCPSP_REGISTRATION_ENABLED=true`.

| Tool | What it does | Changes data |
|---|---|---|
| `registration_find_guest` | Does a guest exist for this email, has the invitation been accepted, access per managed site | no |
| `registration_onboard_learner` | **Initial registration**: invite (if needed) + read access to CourseCatalog | yes |
| `registration_invite_guest` | Invite only (sends the invitation email); returns the existing guest if there is one | yes |
| `registration_grant_site_access` | Add an existing guest to a managed site's Visitors group (read) | yes |
| `registration_revoke_site_access` | Remove a guest from a managed site's Visitors group; the account is kept | yes (destructive) |

Rules the server enforces, whatever the caller asks:

- **Guests only.** An email that belongs to a member (staff) account is refused (`memberAccount`).
  Emails in `MCPSP_ALLOWED_EMAIL_DOMAINS` or `MCPSP_REGISTRATION_BLOCKED_EMAIL_DOMAINS` are never invited.
- **Read access only**, through each site's Visitors group. No tool grants edit or owner rights.
- **Managed sites only**: `MCPSP_REGISTRATION_CATALOG_SITE_URL` plus `MCPSP_REGISTRATION_SITES`.
  Anything else is `invalidInput`.
- **Idempotent**: repeating a call changes nothing and reports `invited: false` / `changed: false`.
- **Audited**: every call is logged with the caller, the email and the outcome.

## Who may call them

On top of the normal server checks (Entra token, allowed email domain, or an allowlisted app with
`MCP.Access`), the token must carry the app role **`Registration.Manage`**:

| Caller | How it gets the role |
|---|---|
| Staff member using Claude | Entra → Enterprise applications → *AnikaTech MCP SharePoint Server* → Users and groups → add the user with role *Registration Manager*, or `register-app.ps1 -RegistrationUsers` |
| An automation app (e.g. the future Shopify agent) | That app's API permissions → *My APIs* → MCP server app → Application permissions → `MCP.Access` **and** `Registration.Manage` → admin consent; add its client id to `MCPSP_ALLOWED_CLIENT_APP_IDS` |

Staff without the role can still use the read-only `sharepoint_*` tools. On Entra ID Free, roles are
assigned to individual users; assigning them to groups needs P1.

## Two Entra apps

| App | Used for | SharePoint/Graph rights | Credential |
|---|---|---|---|
| **AnikaTech MCP SharePoint Server** (`76242aaf-…`) | Inbound auth (users/apps call the server) + reading SharePoint | `Sites.Selected` read grants | client secret |
| **AnikaTech MCP Registration** (new) | All writes: invitations and Visitors-group membership. Also used by the onboarding worker | Graph `User.Invite.All`, `User.Read.All`; SharePoint `Sites.Selected` with **fullcontrol on the managed sites only**; directory role *Guest Inviter* | certificate |

Why a second app: the read app is what every MCP request runs as. Keeping write rights in a
separate app with a certificate means a leaked read secret cannot invite anyone or change site
access. Full control on the managed sites is needed because adding people to a SharePoint group
requires the *Manage permissions* right.

## Tenant settings (`configure-tenant.ps1`)

| Setting | Target | Why |
|---|---|---|
| Guest invitations | admins + Guest Inviter role only | Guests arrive through the registration app, not ad hoc. `-AllowMemberInvites` keeps staff able to invite |
| Guest directory access | most restricted | Learners cannot browse your users and groups |
| Join by verifying email | off | No one joins the tenant without an invitation |
| Guest self-service sign-up | off | Same |
| Email one-time passcode | on for guests | Learners without a Microsoft account sign in with a code to their email |
| Security defaults | on | MFA registration for everyone (Authenticator), including staff. Not changed if `-SkipSecurityDefaults` |
| SharePoint external sharing (tenant) | at least *existing guests* | Needed for guests to be added to sites. Only raised if it is currently off; never lowered |
| Resharing by guests | off | Guests cannot share content onwards |
| Managed sites | *existing guests only* | Nobody can share a course site with new outsiders. Via PnP (`-PnPClientId`) or the admin centre |

> **Staff impact.** Restricting invitations stops staff inviting guests from Teams/SharePoint.
> Security defaults asks every staff member to register Microsoft Authenticator within 14 days.
> Check both before running without `-WhatIf`.

## Setup, in order

Run in PowerShell 7 as a **Global Administrator**. Every script shows its plan and asks before changing anything.

```powershell
# 1. Tenant settings: look first, then apply
.\scripts\entra\configure-tenant.ps1 -TenantId anikatech.onmicrosoft.com `
    -SiteUrls https://anikatech.sharepoint.com/sites/CourseCatalog -WhatIf
.\scripts\entra\configure-tenant.ps1 -TenantId anikatech.onmicrosoft.com `
    -SiteUrls https://anikatech.sharepoint.com/sites/CourseCatalog

# 2. Complete the MCP server app (adopts the portal-created app; removes Sites.FullControl.All;
#    adds the Registration.Manage role; assigns it to you)
.\scripts\entra\register-app.ps1 -TenantId anikatech.onmicrosoft.com `
    -AppId 76242aaf-1fef-46c5-8ddc-a710f258d1f3 `
    -Sites https://anikatech.sharepoint.com/sites/CourseCatalog `
    -RegistrationUsers you@anikatechsolution.co.uk

# 3. Register the write app (writes scripts\entra\registration-cert.pem once; git-ignored)
#    -ListSiteUrls: sites whose lists the list write tools may change ("write" grant).
.\scripts\entra\register-write-app.ps1 -TenantId anikatech.onmicrosoft.com `
    -SiteUrls https://anikatech.sharepoint.com/sites/CourseCatalog `
    -ListSiteUrls https://anikatech.sharepoint.com/sites/AnikaTechAcademy
```

For the list write tools, the read app also needs read on the list site (so `sharepoint_list_items`
works there) and callers need the `Lists.Write` role: re-run step 2 with
`-Sites <catalog>,<list site> -ListWriteUsers <you>`. Tool reference: [TOOLS.md](TOOLS.md).

**4. Check it locally** (read-only), using `.env`:

```
MCPSP_BACKEND=graph
MCPSP_TENANT_ID=anikatech.onmicrosoft.com
MCPSP_GRAPH_CLIENT_ID=76242aaf-1fef-46c5-8ddc-a710f258d1f3
MCPSP_GRAPH_CLIENT_SECRET=<read app secret>
MCPSP_ALLOWED_EMAIL_DOMAINS=anikatechsolution.co.uk
MCPSP_REGISTRATION_ENABLED=true
MCPSP_REGISTRATION_CLIENT_ID=<write app client id>
MCPSP_REGISTRATION_CLIENT_CERTIFICATE_FILE=scripts/entra/registration-cert.pem
MCPSP_REGISTRATION_CATALOG_SITE_URL=https://anikatech.sharepoint.com/sites/CourseCatalog
MCPSP_LIST_WRITE_ENABLED=true
MCPSP_LIST_WRITE_SITES=https://anikatech.sharepoint.com/sites/AnikaTechAcademy
MCPSP_LIST_WRITE_SCHEMA_PATH=academy-records-schema.json
MCPSP_LIST_WRITE_DELETABLE_LISTS=IdempotencyClaims,SeatReservations
```

```powershell
mcp-sharepoint check-registration --email someone@example.com
mcp-sharepoint check-list-write --list IdempotencyClaims   # write smoke test; leaves nothing behind
```

Then try a real registration with your own personal email through the test console
(`.\scripts\dev.ps1` → http://127.0.0.1:8080/console/ → Tools → `registration_onboard_learner`).
Locally the server runs without inbound auth, so the role check is skipped.

**5. Google Cloud.** Fill in the `REGISTRATION_*` block of `scripts/gcp/config.env`, then:

```bash
scripts/gcp/setup.sh scripts/entra/registration-cert.pem    # stores the certificate secret
rm scripts/entra/registration-cert.pem
scripts/gcp/deploy.sh
```

## Adding a course site later

1. `register-write-app.ps1 -SiteUrls <catalog>,<new course site>` grants the write app full
   control on the new site (existing grants are kept).
2. Add the site to `REGISTRATION_SITES` and redeploy.
3. Set the site's sharing to *existing guests only*.

## Rotating the certificate

`register-write-app.ps1 -NewCertificate` replaces the app's certificate. Run
`scripts/gcp/setup.sh --rotate <pem>` and redeploy **straight away**: the old certificate
stops working as soon as it is replaced.
