# MCP tools: reference and usage

The SharePoint MCP server exposes 13 tools in three groups. Which groups are on depends on the
deployment; who may call them depends on app roles in the caller's Entra token.

| Group | Tools | On when | Caller needs |
|---|---|---|---|
| Read | `sharepoint_list_sites`, `sharepoint_get_site`, `sharepoint_list_lists`, `sharepoint_list_items`, `sharepoint_get_item` | always | server access only |
| List writes | `sharepoint_create_item`, `sharepoint_update_item`, `sharepoint_delete_item` | `MCPSP_LIST_WRITE_ENABLED=true` | app role **`Lists.Write`** |
| Registration | `registration_find_guest`, `registration_invite_guest`, `registration_onboard_learner`, `registration_grant_site_access`, `registration_revoke_site_access` | `MCPSP_REGISTRATION_ENABLED=true` | app role **`Registration.Manage`** |

**Server access** (every tool): an Entra token for `api://76242aaf-1fef-46c5-8ddc-a710f258d1f3`
(scope `access_as_user`) from a user in an allowed email domain (`anikatechsolution.co.uk`), or an
app-only token from an allowlisted app holding the `MCP.Access` role. Locally (`MCPSP_AUTH_MODE=none`)
there is no token and the role checks are skipped.

## AnikaTech configuration

| | Site |
|---|---|
| Writable lists (list write tools) | `https://anikatech.sharepoint.com/sites/AnikaTechAcademy` (default for `site_url`) |
| Lists on that site (checked 2026-12-02) | AgentAuditLog, AssessmentAttempts, Bookings, Campaigns, Certificates, Communications, ConsentRecords, Contacts, CourseBatches, Courses, Enrolments, Entitlements, FunnelEvents, Leads, LearningRoadmaps, ReviewItems, Suppressions; hidden: CapacityCounters, IdempotencyClaims, SeatReservations |
| Records schema | the funnel's `lists.json`, `schemaVersion` 2026-12-02 (bundled as `academy-records-schema.json`) |
| Deletable lists | IdempotencyClaims, SeatReservations |
| Catalog site (every learner gets read) | `https://anikatech.sharepoint.com/sites/CourseCatalog` |
| Course sites (granted on purchase) | none yet (`MCPSP_REGISTRATION_SITES`) |
| Readable sites (read tools) | the sites the read app has a `Sites.Selected` read grant on |

## Results and errors

Every tool returns structured JSON (`structuredContent`, also as text). Failures come back as a tool
error (`isError: true`) with:

```json
{"error": {"code": "invalidInput", "message": "...", "status": 400, "request_id": "..."}}
```

| `code` | Status | Meaning | What to do |
|---|---|---|---|
| `invalidInput` | 400 | Bad argument: unknown site, list or column not in the schema, wrong value type, missing etag, staff email, ... (SharePoint's own 400s on writes are reported as this too) | Fix the argument; the message names the column, never the value |
| `itemNotFound` | 404 | Site, list, item or guest does not exist | Check names; list first |
| `forbidden` | 403 | The caller lacks the app role, or a delete in a list that is not deletable | Assign `Lists.Write` / `Registration.Manage`; deletes: see below |
| `conflict` | 409 | A value in a unique column already exists (SharePoint itself answers 400; mapped) | Expected for claims: the first writer won. Never retried by the server |
| `preconditionFailed` | 412 | The item changed since you read it (stale `etag`) | Read it again, re-apply, retry |
| `throttled` | 429 | Graph still throttling after the server's own retries | Back off, retry later |
| `memberAccount` | 409 | The email belongs to a staff (member) account | Registration tools only manage guests |
| `accessDenied` | 403 | SharePoint refused: the app has no grant on that site | Grant the site (`register-write-app.ps1`) |
| `internalError` | 500 | Unexpected server error (logged) | Retry with backoff; report if it persists |
| other Graph codes | 5xx | SharePoint/Graph failure | Retry with backoff |

Pagination: list tools return `next_page_token`; pass it back as `page_token`.

---

## Read tools (read-only, idempotent)

`site` accepts a URL (`https://anikatech.sharepoint.com/sites/AnikaTechAcademy`), a Graph site id
(`host,guid,guid`) or `root`. `list` accepts a list title (`Contacts`) or its id (GUID).

### `sharepoint_list_sites`
Search the sites the server can read.

Site search needs a tenant-wide Graph permission (`Sites.Read.All`). With `Sites.Selected` only (the
AnikaTech set-up) Graph refuses it: `accessDenied`, 403. Pass site URLs to the other tools instead.

| Arg | Type | Default | |
|---|---|---|---|
| `search` | string | `*` | keyword; `*` = all |
| `top` | int 1-200 | 25 | page size |
| `page_token` | string | | from the previous page |

Returns `{sites: [{id, name, display_name, web_url, description, created, last_modified}], next_page_token}`.

### `sharepoint_get_site`
`{site}` → `{id, name, display_name, web_url, description, hostname, is_root, is_personal_site, created, last_modified}`.

### `sharepoint_list_lists`
Lists and libraries in a site.

| Arg | Type | Default |
|---|---|---|
| `site` | string, required | |
| `include_hidden` | bool | false |
| `top` | int 1-200 | 100 |
| `page_token` | string | |

Returns `{site_id, lists: [{id, name, display_name, description, web_url, template, is_document_library, hidden, ...}], next_page_token}`.

### `sharepoint_list_items`
Query a list. **Use this first to learn a list's column internal names** (the keys of `fields`).

| Arg | Type | Default | Example |
|---|---|---|---|
| `site` | string, required | | `https://anikatech.sharepoint.com/sites/AnikaTechAcademy` |
| `list` | string, required | | `Contacts` |
| `filter` | OData `$filter` | | `fields/Email eq 'asha@example.com'` |
| `order_by` | OData `$orderby` | | `fields/Modified desc` |
| `fields` | string[] | all | `["Title", "Email", "Status"]` |
| `top` | int 1-200 | 25 | |
| `page_token` | string | | |

Returns `{site_id, list_id, items: [ListItem], next_page_token}` where
`ListItem = {id, web_url, content_type, created, created_by, last_modified, last_modified_by, etag, fields: {...}}`.
`etag` changes on every update; pass it to `sharepoint_update_item` / `_delete_item`.

On the writable (records) site a `filter` or `order_by` on a **non-indexed** column fails with a
Graph 400 instead of being allowed with the "may fail randomly" header; filter only on indexed
columns there (`indexed: true` in the schema). Elsewhere non-indexed filters are allowed.
Hidden lists (`IdempotencyClaims`, `SeatReservations`, `CapacityCounters`) are reachable by title.

### `sharepoint_get_item`
`{site, list, item_id}` → one `ListItem` with all columns.

---

## List write tools (role `Lists.Write`)

Only the writable sites can be written to; `site_url` defaults to the first one
(`AnikaTechAcademy`). Items only: these tools cannot create lists, change columns, or change
permissions. Every check below happens **before** any SharePoint call.

**Records schema.** On AnikaTech the server loads the funnel's `lists.json`
(`MCPSP_LIST_WRITE_SCHEMA_PATH=academy-records-schema.json`, bundled, `schemaVersion` shown by
`check-config`). Then only its lists (by title) and columns are accepted: every `fields[].name`
(including `planned`), plus `RecordId`, `CreatedUtc`, `UpdatedUtc` unless the list has
`standardFields: false`; `Title` only where the schema lists it (Courses). System fields
(`Author`, `ContentType`, anything with `@` or `.`) are refused. Values: Text ≤ 255 chars,
Note ≤ 63,999, Number (not bool), Boolean, DateTime (ISO 8601 UTC ending in `Z`), Choice (exact,
case-sensitive). `null` clears a column except `required` ones; `required` columns must be present on
create; at most 60 fields per call. Without a schema (other deployments) any column internal name and
the generic value table below are accepted. Writes run as the write app "AnikaTech MCP Registration", so SharePoint shows that app
as *Created by* / *Modified by*; the audit log records the real caller.

**`fields`** is an object of **column internal name → value**:

| Column type | Value | Example |
|---|---|---|
| Single line / multi line text, Choice | string | `"Status": "Registered"` |
| Number, Currency | number | `"Amount": 49.99` |
| Yes/No | boolean | `"Paid": true` |
| Date and time | ISO 8601 string (UTC) | `"StartDate": "2026-12-02T10:00:00Z"` |
| Choice (multi) | list + type | `"Tags": ["a","b"], "Tags@odata.type": "Collection(Edm.String)"` |
| Lookup / Person | `<Column>LookupId` | `"CourseLookupId": 7` |
| Lookup / Person (multi) | list + type | `"CoursesLookupId": [1,2], "CoursesLookupId@odata.type": "Collection(Edm.Int32)"` |
| Clear a value | null | `"Notes": null` |

The lookup / multi-value rows apply only without a schema (the records schema has no such columns).
Internal names can differ from display names (spaces become `_x0020_`, renamed columns keep their
original name): read an item with `sharepoint_list_items` to see them. Without a schema: at most 100
fields per call; no nested objects; text up to 65,536 characters.

### `sharepoint_create_item` (not idempotent)
| Arg | Type | |
|---|---|---|
| `list` | string, required | the list title (with a schema; otherwise title or id) |
| `fields` | object, required | see above; schema `required` columns must be present |
| `site_url` | string | a writable site; default AnikaTechAcademy |

Returns the new `ListItem` with its `id` and `etag`. **Calling twice creates two items**, unless a
column is unique in the list (`unique: true`, e.g. `EmailNormalized`, `ClaimKey`, `SeatKey`): then
the second call fails with **`conflict`**. Rely on that, not on "query first, then create", which is a
race. A create is never retried after a server error, so the server cannot create a duplicate itself.

```json
{"list": "Contacts",
 "fields": {"EmailNormalized": "asha@example.com", "DisplayName": "Asha Patel", "Status": "Active"}}
```

### `sharepoint_update_item` (conditional, not idempotent)
| Arg | Type | |
|---|---|---|
| `list` | string, required | |
| `item_id` | string of digits, required | e.g. `"42"` |
| `etag` | string, required | from your last read or write; sent as `If-Match` |
| `fields` | object, required | only these columns change |
| `site_url` | string | default AnikaTechAcademy |

Returns the updated `ListItem` with its **new** `etag`. If the item changed since your read:
**`preconditionFailed`**; read it again and retry. There is no update without an etag. A duplicate
in a unique column: `conflict`.

### `sharepoint_delete_item` (idempotent, destructive)
`{list, item_id, etag?, site_url?}` → `{site_url, list, item_id, deleted}`. `deleted: false` means
it was already gone (no error). With `etag`, a changed item fails with `preconditionFailed`.

**Only in `MCPSP_LIST_WRITE_DELETABLE_LISTS`**: on AnikaTech `IdempotencyClaims` and
`SeatReservations` (owner decision, 2 Dec 2026). Any other list → `forbidden` before any SharePoint
call. Treat deletes as permanent; use a status column elsewhere.

---

## Registration tools (role `Registration.Manage`)

Guests only (staff emails and staff domains are refused), read access only (the site's Visitors
group), managed sites only, all idempotent.

| Tool | Args | Returns |
|---|---|---|
| `registration_find_guest` | `email` | `{email, exists, user_id, user_type, invitation_state, account_enabled, created, sites: [{site_url, access}]}` |
| `registration_onboard_learner` | `email`, `display_name?` | `{guest, invited, granted: {site_url, access, changed}}`: invite if needed + catalog read |
| `registration_invite_guest` | `email`, `display_name?` | `{guest, invited}`: invite only, sends the invitation email |
| `registration_grant_site_access` | `email`, `site_url?` (default catalog) | `{email, site_url, access: "read", changed}` |
| `registration_revoke_site_access` | `email`, `site_url` | `{email, site_url, access: "none", changed}`; the guest account is kept |

`invitation_state` is `PendingAcceptance` until the learner accepts the email invitation, then `Accepted`.

---

## Typical flows

**Claim (first writer wins):** `sharepoint_create_item {list: "IdempotencyClaims", fields: {ClaimKey: k}}`
→ success = you own it; `conflict` = someone else does. Release: `sharepoint_delete_item` on the claim.

**Optimistic update:** `sharepoint_get_item` (or `_list_items`) → change → `sharepoint_update_item`
with its `etag` → on `preconditionFailed` read again and retry (e.g. `CapacityCounters.ReservedCount`).

**New learner registers** (one Contacts row per email, plus catalog access):
1. `sharepoint_create_item` `{list: "Contacts", fields: {EmailNormalized: "asha@example.com", ...}}`
2. `conflict` → the contact exists: `sharepoint_list_items` with `filter: "fields/EmailNormalized eq 'asha@example.com'"`, then `sharepoint_update_item` with its `etag`
3. `registration_onboard_learner` `{email, display_name}`

**Course purchased:** `registration_grant_site_access {email, site_url: <course site>}` (the course
site must be in `MCPSP_REGISTRATION_SITES`), then record it with `sharepoint_create_item` / `_update_item`.

**Access expires:** `registration_revoke_site_access {email, site_url}`, then update the record.

## Testing

* Locally with sample data: `MCPSP_BACKEND=fake`, `.\scripts\dev.ps1`, http://127.0.0.1:8080/console/.
  The fake adds each writable site with the schema's lists (without a schema: `Registrations`,
  `Enrolments`), shared by the read and write tools. Like SharePoint it enforces unique columns
  (`conflict`), changes the etag on every update (`preconditionFailed` when stale), and refuses
  filters on non-indexed schema columns. Filters: `fields/X eq 'v'` joined with `and`.
* Against the tenant: `MCPSP_BACKEND=graph` in `.env` (see docs/REGISTRATION.md), same console.
* Setup checks: `mcp-sharepoint check-list-write --list IdempotencyClaims` (create, duplicate →
  conflict, update with etag, stale etag → preconditionFailed, delete, delete again; passed live
  2 Dec 2026),
  `mcp-sharepoint check-registration --email <email>` (read-only).
