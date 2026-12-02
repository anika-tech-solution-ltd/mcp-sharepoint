# Guest onboarding (Shopify → Entra guest → CourseCatalog)

A scheduled worker on Google Cloud that turns verified Shopify registrations into Entra guest
accounts with **read** access to the CourseCatalog site.

```
Cloud Scheduler (every 15 min)
  └─▶ Cloud Run job "guest-onboarding"  (mcp-sharepoint onboard run)
        1. Shopify: customers not yet tagged entra-onboarded / entra-onboarding-failed
        2. Rule:    verified email + verified mobile + not a staff domain
        3. Entra:   reuse the guest with that email, or invite one (invitation email → CourseCatalog)
        4. SharePoint: add the guest to CourseCatalog's Visitors group (read)
        5. Shopify: tag the customer entra-onboarded
```

It is a rules-based job, not an AI agent: the same input always gives the same result, and
every decision is logged. It is separate from the MCP server: it has its own Entra app, its own
service accounts and its own secrets, and the MCP server app stays read-only.

## How it stays safe to re-run

There is no database. **Shopify tags record the outcome**, and every step is idempotent:

| Situation | What happens |
|---|---|
| Run dies after inviting, before tagging | Next run finds the existing guest by email; no second invitation email |
| Guest already in Visitors | Adding again changes nothing |
| Graph / SharePoint / Shopify outage | `failed_retry`; tried again next run; job exits 1 (visible in Cloud Run) |
| Entra rejects the address (400), or several directory users match | Tagged `entra-onboarding-failed` for a person to review |
| Email belongs to a **member** (staff) account | Tagged `entra-onboarding-failed`; never added as a learner |
| More than `ONBOARD_MAX_INVITES_PER_RUN` (50) eligible | The rest are `deferred` to the next run |

To retry a failed customer after fixing the cause: remove the `entra-onboarding-failed` tag in Shopify.

Logs carry the Shopify customer id and the Entra guest id, never email addresses or phone numbers.

## The eligibility rule

`src/mcp_sharepoint/onboarding/eligibility.py`. A customer qualifies when:

1. `defaultEmailAddress` is present and `verifiedEmail` is true
2. `defaultPhoneNumber` is present **and** flagged as verified:
   the tag `ONBOARD_PHONE_VERIFIED_TAG` (default `phone_verified`), or, if set,
   the metafield `ONBOARD_PHONE_VERIFIED_METAFIELD` (`namespace.key`) equals `true`
3. the email domain is not in `ONBOARD_INTERNAL_EMAIL_DOMAINS`
4. not already tagged onboarded / failed

> **Caveat on `verifiedEmail`.** Shopify sets it to true for customers created in the admin or by
> the API. It only proves ownership for customers who registered themselves (customer accounts
> sign in with a one-time code sent to the email). Do not create learner accounts by hand in
> the admin unless you have verified the address yourself.

> **Mobile verification is not set up yet.** Shopify does not verify phone numbers on its own.
> Choose an SMS-verification app or flow that, after the customer enters the code, adds a tag
> (e.g. `phone_verified`) or sets a boolean metafield. Point the config at whichever it uses.
> Make sure customers cannot set that tag/metafield themselves.

## One-time setup

### 1. Entra tenant settings (admin centre)

- **External Identities → External collaboration settings**
  - Guest invite restrictions: allow admins and users in the *Guest Inviter* role (or more). If it
    is set to "no one", app invitations are blocked too.
  - Collaboration restrictions: allow invitations to any domain, or keep a deny list.
  - Enable **email one-time passcode** for guests (learners without a Microsoft account sign in
    with a code sent to their email).
- **MFA (Entra ID Free):** keep **security defaults** on. Everyone must register Microsoft
  Authenticator, and MFA is prompted when Microsoft judges it necessary, not on every sign-in.
  **Test with one real guest** that the MFA registration prompt appears as you expect before go-live.

### 2. SharePoint

- SharePoint admin centre → **Policies → Sharing**: external sharing at least *Existing guests*.
- CourseCatalog site → **Sharing**: *Existing guests only* (guests are added by the worker; nobody
  can share the site with new outsiders ad hoc).

### 3. Onboarding app registration

```powershell
.\scripts\entra\register-onboarding-app.ps1 -TenantId anikatech.onmicrosoft.com `
    -CatalogSiteUrl https://anikatech.sharepoint.com/sites/CourseCatalog
```

Creates "AnikaTech Guest Onboarding" with **User.Invite.All**, **User.Read.All** (Graph) and
**Sites.Selected** (SharePoint) + `fullcontrol` on CourseCatalog only, and a certificate. The
private key is written once to `scripts/entra/onboarding-cert.pem` (git-ignored).

Why full control on that one site: adding people to a SharePoint group needs the *Manage
permissions* right, which only full control includes. Graph cannot change SharePoint group membership.

### 4. Shopify app

Create the app in the Shopify **Dev Dashboard** (admin-created custom apps can no longer be made):

1. Create an app, e.g. "Entra guest onboarding".
2. Access scopes: `read_customers`, `write_customers` (to add the two tags). Nothing else.
3. **Protected customer data**: request access to name, email and phone.
4. Release the version and **install it on the store**.
5. Settings → copy the **Client ID** (config) and **Client secret** (Secret Manager, next step).

The worker uses the client credentials grant: it exchanges id + secret for a 24-hour token on
each run. Rotate the secret in the Dev Dashboard, then `onboarding-setup.sh --rotate`.

### 5. Google Cloud

Fill in the `ONBOARD_*` block of `scripts/gcp/config.env`, then:

```bash
scripts/gcp/onboarding-setup.sh scripts/entra/onboarding-cert.pem   # secrets + service accounts
rm scripts/entra/onboarding-cert.pem
scripts/gcp/onboarding-deploy.sh --run-now                          # job + 15-minute schedule
```

It starts with `ONBOARD_DRY_RUN=true`: the job reports who *would* be onboarded and changes
nothing. Check the logs, then set `ONBOARD_DRY_RUN=false` and deploy again.

## Running locally

```powershell
mcp-sharepoint onboard run --dry-run      # fake Shopify/Entra/SharePoint with sample customers
mcp-sharepoint onboard check-config       # validate ONBOARD_* settings, print the non-secret summary
```

## Operating it

```bash
gcloud run jobs execute guest-onboarding --region europe-west2 --wait          # run now
gcloud scheduler jobs pause guest-onboarding-schedule --location europe-west2  # stop onboarding
gcloud logging read 'resource.type="cloud_run_job" AND jsonPayload.event="onboarding_customer"' --limit 50
```

Each run logs one `onboarding_customer` record per customer (`outcome`, `reason`) and one
`onboarding_run` summary. A failed execution in Cloud Run means at least one customer will be retried.

## Tests

- Unit: `tests/unit/test_onboarding_*.py`, `test_shopify_client.py`
- Regression: `tests/regression/scenarios/onboarding/*.json`. Add a JSON file for each new
  journey (customers, directory state, failures, and the expected outcome per run).

## Next: course purchases

The same pattern extends to paid courses: an order for a course product → add the guest to that
course site's Visitors group, with an end date. That needs a record of the end date (Shopify
order metafield or a small Firestore collection) and a daily expiry pass. It is not built yet.
