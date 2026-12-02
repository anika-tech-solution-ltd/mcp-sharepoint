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
| Lists on that site (checked 2026-12-02) | AgentAuditLog, AssessmentAttempts, Bookings, Campaigns, Certificates, Communications, ConsentRecords, Contacts, CourseBatches, Courses, Enrolments, Entitlements, FunnelEvents, Leads, LearningRoadmaps, ReviewItems, Suppressions |
| Catalog site (every learner gets read) | `https://anikatech.sharepoint.com/sites/CourseCatalog` |
| Course sites (granted on purchase) | none yet (`MCPSP_REGISTRATION_SITES`) |
| Readable sites (read tools) | the sites the read app has a `Sites.Selected` read grant on |

## Results and errors

Every tool returns structured JSON (`structuredContent`, also as text). Failures come back as a tool
error (`isError: true`) with:

```json
{"error": {"code": "invalidInput", "message": "...", "status": 400}}
```

| `code` | Meaning | What to do |
|---|---|---|
| `invalidInput` | Bad argument: unknown site, bad field name, staff email, ... | Fix the argument; the message says what |
| `itemNotFound` | Site, list, item or guest does not exist | Check names; list first |
| `forbidden` | The caller lacks the app role for this tool | Assign `Lists.Write` / `Registration.Manage` |
| `memberAccount` | The email belongs to a staff (member) account | Registration tools only manage guests |
| `accessDenied` (403) | SharePoint refused: the app has no grant on that site | Grant the site (`register-write-app.ps1`) |
| `internalError` | Unexpected server error (logged) | Retry later; report if it persists |

Pagination: list tools return `next_page_token`; pass it back as `page_token`.

---

## Read tools (read-only, idempotent)

`site` accepts a URL (`https://anikatech.sharepoint.com/sites/AnikaTechAcademy`), a Graph site id
(`host,guid,guid`) or `root`. `list` accepts a list title (`Contacts`) or its id (GUID).

### `sharepoint_list_sites`
Search the sites the server can read.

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
`ListItem = {id, web_url, content_type, created, created_by, last_modified, last_modified_by, fields: {...}}`.

### `sharepoint_get_item`
`{site, list, item_id}` → one `ListItem` with all columns.

---

## List write tools (role `Lists.Write`)

Only the writable sites can be written to; `site_url` defaults to the first one
(`AnikaTechAcademy`). Items only: these tools cannot create lists, change columns, or change
permissions. Writes run as the write app "AnikaTech MCP Registration", so SharePoint shows that app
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

Internal names can differ from display names (spaces become `_x0020_`, renamed columns keep their
original name): read an item with `sharepoint_list_items` to see them. Rules: at most 100 fields per
call; no nested objects; text up to 65,536 characters.

### `sharepoint_create_item` (not idempotent)
| Arg | Type | |
|---|---|---|
| `list` | string, required | title or id |
| `fields` | object, required | see above; `Title` is usually required |
| `site_url` | string | a writable site; default AnikaTechAcademy |

Returns the new `ListItem` (use its `id` for updates). **Calling twice creates two items**: when a
duplicate matters (e.g. one registration per email), query with `sharepoint_list_items` and a
`filter` first, then create or update.

```json
{"list": "Contacts",
 "fields": {"Title": "Asha Patel", "Email": "asha@example.com", "Status": "Registered"}}
```

### `sharepoint_update_item` (idempotent)
| Arg | Type | |
|---|---|---|
| `list` | string, required | |
| `item_id` | string of digits, required | e.g. `"42"` |
| `fields` | object, required | only these columns change |
| `site_url` | string | default AnikaTechAcademy |

Returns the updated `ListItem`.

### `sharepoint_delete_item` (idempotent, destructive)
`{list, item_id, site_url?}` → `{site_url, list, item_id, deleted}`. `deleted: false` means it was
already gone. Treat deletes as permanent; prefer a status column (e.g. `Status: "Cancelled"`) when
history matters.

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

Column names below (`Email`, `Status`) are illustrative: read a real item first to get each list's internal names.

**New learner registers** (one row per learner in a list, plus catalog access):
1. `sharepoint_list_items` `{site: AnikaTechAcademy, list: "Contacts", filter: "fields/Email eq 'asha@example.com'"}`
2. none found → `sharepoint_create_item` `{list: "Contacts", fields: {...}}`; found → `sharepoint_update_item`
3. `registration_onboard_learner` `{email, display_name}`
4. `sharepoint_update_item` with the outcome (e.g. `Status: "Invited"`)

**Course purchased:** `registration_grant_site_access {email, site_url: <course site>}` (the course
site must be in `MCPSP_REGISTRATION_SITES`), then record it with `sharepoint_create_item` / `_update_item`.

**Access expires:** `registration_revoke_site_access {email, site_url}`, then update the record.

## Testing

* Locally with sample data: `MCPSP_BACKEND=fake`, `.\scripts\dev.ps1`, http://127.0.0.1:8080/console/.
  The fake writable site has lists `Registrations` and `Enrolments`.
* Against the tenant: `MCPSP_BACKEND=graph` in `.env` (see docs/REGISTRATION.md), same console.
* Setup checks: `mcp-sharepoint check-list-write --list <title>` (creates and deletes a test item),
  `mcp-sharepoint check-registration --email <email>` (read-only).
