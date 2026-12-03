<#
.SYNOPSIS
    Checks the app registration works the way the MCP server will use it: app-only
    (client id + secret) token for Microsoft Graph, then read SharePoint. Read-only.

.DESCRIPTION
    1. Gets an app-only token straight from the Entra token endpoint (same call MSAL makes)
       and shows the exact AADSTS error if the secret / client id / tenant is wrong
    2. Shows the application permissions in the token and warns if they are broader than needed
    3. Searches sites, reads one site, its lists and a few items

    The secret is never printed or saved. Sources, in order:
      -FromClipboard           read it from the clipboard (most reliable - copy the secret VALUE first)
      $env:MCPSP_GRAPH_CLIENT_SECRET   if set (e.g. loaded from .env)
      otherwise a hidden prompt (paste with right-click or Ctrl+Shift+V if Ctrl+V does not work)

.EXAMPLE
    .\scripts\entra\test-app.ps1 -TenantId anikatech.onmicrosoft.com -ClientId <client-id> `
        -SiteUrl https://anikatech.sharepoint.com/sites/CourseCatalog -FromClipboard
#>
param(
    [Parameter(Mandatory = $true)][string]$TenantId,
    [Parameter(Mandatory = $true)][string]$ClientId,
    [string]$SiteUrl = "",
    [switch]$FromClipboard
)
$ErrorActionPreference = "Stop"
$GraphBase = "https://graph.microsoft.com/v1.0"
$script:token = $null
$script:failed = 0

function Write-Result([string]$State, [string]$Name, [string]$Detail = "") {
    $colour = @{ PASS = "Green"; FAIL = "Red"; WARN = "Yellow" }[$State]
    Write-Host ("{0,-5} {1}" -f $State, $Name) -ForegroundColor $colour
    if ($Detail) { Write-Host "      $Detail" -ForegroundColor ($State -eq "PASS" ? "DarkGray" : $colour) }
    if ($State -eq "FAIL") { $script:failed++ }
}

function Get-ErrorText($err) {
    # Entra / Graph return JSON error bodies; show the useful part.
    $raw = $err.ErrorDetails.Message
    if ($raw) {
        try {
            $j = $raw | ConvertFrom-Json
            if ($j.error_description) { return ($j.error_description -split "`r?`n")[0] }
            if ($j.error.message) { return "$($j.error.code): $($j.error.message)" }
        } catch { }
        return $raw
    }
    return $err.Exception.Message
}

function Get-Graph([string]$Path) {
    Invoke-RestMethod -Method GET -Uri "$GraphBase/$Path" -Headers @{ Authorization = "Bearer $script:token" }
}

function ConvertFrom-JwtPayload([string]$Jwt) {
    $part = $Jwt.Split(".")[1].Replace("-", "+").Replace("_", "/")
    switch ($part.Length % 4) { 2 { $part += "==" } 3 { $part += "=" } }
    [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($part)) | ConvertFrom-Json
}

# --- 1. Read and sanity-check the secret (never displayed) ------------------------------------
if ($FromClipboard) {
    $secret = Get-Clipboard -Raw
    $source = "clipboard"
} elseif ($env:MCPSP_GRAPH_CLIENT_SECRET) {
    $secret = $env:MCPSP_GRAPH_CLIENT_SECRET
    $source = "MCPSP_GRAPH_CLIENT_SECRET"
} else {
    $secure = Read-Host -AsSecureString "Client secret VALUE for $ClientId"
    $secret = [System.Net.NetworkCredential]::new("", $secure).Password
    Remove-Variable secure
    $source = "prompt"
}
$secret = "$secret".Trim()

if (-not $secret) {
    Write-Result FAIL "Client secret" "Empty secret from $source. Try -FromClipboard after copying the secret Value."
    exit 1
}
if ($secret -match '^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$') {
    Write-Result FAIL "Client secret" ("That is a GUID - it looks like the Secret ID. Use the secret VALUE " +
        "(shown only once at creation; create a new secret if you no longer have it).")
    exit 1
}
if ($secret.Length -lt 30) {
    # Entra secret values are ~40 characters. A tiny value almost always means the paste failed
    # (e.g. Ctrl+V into a hidden prompt captured the control character, not the text).
    Write-Result FAIL "Client secret" ("Only $($secret.Length) character(s) read from $source - the paste did not " +
        "work. Copy the secret Value and re-run with -FromClipboard.")
    exit 1
}
Write-Result PASS "Client secret read from $source" "$($secret.Length) characters (value not shown)"

# --- 2. App-only token -------------------------------------------------------------------------
try {
    $resp = Invoke-RestMethod -Method POST -Uri "https://login.microsoftonline.com/$TenantId/oauth2/v2.0/token" -Body @{
        grant_type    = "client_credentials"
        client_id     = $ClientId
        client_secret = $secret
        scope         = "https://graph.microsoft.com/.default"
    }
    $script:token = $resp.access_token
    Write-Result PASS "App-only token from Entra ID" "expires in $($resp.expires_in)s"
} catch {
    $msg = Get-ErrorText $_
    $hint = switch -Regex ($msg) {
        "AADSTS7000215" { "Wrong secret value. Copy the Value (not the Secret ID) or create a new secret." }
        "AADSTS7000222" { "The secret has expired. Create a new one." }
        "AADSTS700016" { "Client id not found in this tenant - check -ClientId and -TenantId." }
        "AADSTS90002" { "Tenant not found - use the tenant GUID or <name>.onmicrosoft.com." }
        "AADSTS7000218" { "No credential was sent - the secret was empty." }
        default { "" }
    }
    Write-Result FAIL "App-only token from Entra ID" "$msg $(if ($hint) { "`n      Hint: $hint" })"
    exit 1
} finally {
    Remove-Variable secret -ErrorAction SilentlyContinue
}

# --- 3. Permissions in the token ---------------------------------------------------------------
$claims = ConvertFrom-JwtPayload $script:token
$roles = @($claims.roles)
$siteRoles = @($roles | Where-Object { $_ -like "Sites.*" })
if (-not $siteRoles) {
    Write-Result FAIL "SharePoint permission in token" ("No Sites.* role (roles: $($roles -join ', ')). " +
        "Add a Graph APPLICATION permission and click 'Grant admin consent'.")
    exit 1
}
Write-Result PASS "SharePoint permission in token" "roles: $($roles -join ', ')"
$broad = @($roles | Where-Object { $_ -in "Sites.FullControl.All", "Sites.ReadWrite.All", "Sites.Manage.All" })
if ($broad) {
    Write-Result WARN "Least privilege" ("The MCP server only reads. $($broad -join ', ') lets it change or delete " +
        "content in every site. Remove it from the app's API permissions and keep Sites.Selected (or Sites.Read.All).")
}

# --- 4. Read SharePoint ------------------------------------------------------------------------
$site = $null
try {
    $found = @((Get-Graph "sites?search=*&`$top=5").value)
    Write-Result PASS "Site search" "$($found.Count) site(s)$(if ($found) { ': ' + (($found | ForEach-Object webUrl) -join ', ') })"
    if (-not $SiteUrl) {
        if ($found) { $site = $found[0] }
        else { Write-Result WARN "No site to test" "Pass -SiteUrl with a site granted to the app (Sites.Selected)." }
    }
} catch { Write-Result FAIL "Site search" (Get-ErrorText $_) }

if ($SiteUrl) {
    try {
        $u = [Uri]$SiteUrl
        $path = $u.AbsolutePath.TrimEnd("/")
        $site = if ($path) { Get-Graph "sites/$($u.Host):$path" } else { Get-Graph "sites/$($u.Host)" }
        Write-Result PASS "Read site" "$($site.displayName) ($($site.id))"
    } catch {
        Write-Result FAIL "Read site $SiteUrl" ("$(Get-ErrorText $_)`n      Hint: 403/accessDenied = the app " +
            "has no grant on this site (Sites.Selected).")
    }
}

if ($site) {
    try {
        $lists = @((Get-Graph "sites/$($site.id)/lists?`$top=50&`$select=id,displayName,list").value |
            Where-Object { -not $_.list.hidden })
        Write-Result PASS "Read lists" (($lists | ForEach-Object displayName) -join ", ")
        if ($lists) {
            $list = $lists[0]
            $items = @((Get-Graph "sites/$($site.id)/lists/$($list.id)/items?`$top=3&`$expand=fields").value)
            $names = $items | ForEach-Object { $_.fields.Title ?? $_.fields.FileLeafRef ?? $_.id }
            Write-Result PASS "Read items in '$($list.displayName)'" "$($items.Count) item(s): $($names -join ', ')"
        }
    } catch { Write-Result FAIL "Read lists/items" (Get-ErrorText $_) }
}

$script:token = $null
Write-Host ""
if ($script:failed) {
    Write-Host "$($script:failed) check(s) failed." -ForegroundColor Red
    exit 1
}
Write-Host "All checks passed - the app can read SharePoint the way the MCP server will." -ForegroundColor Green
