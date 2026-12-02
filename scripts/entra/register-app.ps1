<#
.SYNOPSIS
    Registers (or updates) the mcp-sharepoint app in Microsoft Entra ID.

.DESCRIPTION
    Creates one app registration that does two jobs (see docs/ENTRA_SETUP.md):
      * Outbound - the server reads SharePoint via Microsoft Graph with an APPLICATION permission
        (Sites.Selected by default, or Sites.Read.All) and a client secret.
      * Inbound  - the app exposes an API (api://<client-id>/access_as_user) that MCP clients must
        get a token for, plus an app role (MCP.Access) for automation callers.

    Idempotent: the app is found by its unique tag, so re-running only adds what is missing.
    Entra generates the Application (client) ID - a globally unique GUID; the API identifier is
    api://<client-id>, which is what the server validates.

    Steps:
      1. App registration (single tenant, v2 tokens, scope, app role, Graph permission,
         public client flows for scripts/get_token.py)
      2. Application ID URI  api://<client-id>
      3. Service principal (enterprise app)
      4. Admin consent: Graph application permission + the app's own access_as_user scope
      5. Optional: restrict sign-in to one Entra group (assignment required)
      6. Optional: Sites.Selected read grants on specific sites
      7. Optional: client secret - copied to the clipboard, never printed or saved

    Requires the Microsoft.Graph.Authentication module and a Global Administrator or Privileged
    Role Administrator (needed to consent to Graph application permissions).

.PARAMETER TenantId
    Directory (tenant) id or primary domain, e.g. anikatechsolution.co.uk.

.PARAMETER GraphPermission
    Sites.Selected (least privilege, recommended) or Sites.Read.All (whole tenant, read-only).

.PARAMETER Sites
    Site URLs to grant read access to (only with Sites.Selected).

.PARAMETER AllowedGroupId
    Object id of the Entra group allowed to use the server. Enables "assignment required".
    Assigning groups needs Entra ID P1 or higher.

.PARAMETER NewSecret
    Create a client secret. Always done when the app is first created.

.EXAMPLE
    .\scripts\entra\register-app.ps1 -TenantId anikatechsolution.co.uk

.EXAMPLE
    .\scripts\entra\register-app.ps1 -TenantId anikatechsolution.co.uk `
        -Sites https://anikatech.sharepoint.com/sites/hr, https://anikatech.sharepoint.com/sites/projects `
        -AllowedGroupId 1b2c3d4e-.... -NewSecret
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$TenantId,
    [string]$DisplayName = "AnikaTech MCP SharePoint Server",
    [ValidateSet("Sites.Selected", "Sites.Read.All")][string]$GraphPermission = "Sites.Selected",
    [string[]]$Sites = @(),
    [string]$AllowedGroupId = "",
    [switch]$NewSecret,
    [ValidateRange(1, 24)][int]$SecretLifetimeMonths = 6,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$AppTag = "anikatech-mcp-sharepoint-server"   # unique marker used to find this app on re-runs
$ScopeValue = "access_as_user"
$AppRoleValue = "MCP.Access"
$GraphAppId = "00000003-0000-0000-c000-000000000000"
$DefaultAccessRoleId = "00000000-0000-0000-0000-000000000000"
$OutFile = Join-Path $PSScriptRoot "registration.json"

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Write-Done([string]$Text) { Write-Host "    $Text" -ForegroundColor Green }
function Write-Skip([string]$Text) { Write-Host "    $Text" -ForegroundColor DarkGray }

function Invoke-Graph {
    # Invoke-MgGraphRequest with retries for Entra replication delays right after creating objects.
    param([string]$Method = "GET", [string]$Uri, $Body = $null, [int]$Attempts = 6)
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            $params = @{ Method = $Method; Uri = "https://graph.microsoft.com/v1.0/$Uri"; OutputType = "PSObject" }
            if ($null -ne $Body) { $params.Body = ($Body | ConvertTo-Json -Depth 10); $params.ContentType = "application/json" }
            return Invoke-MgGraphRequest @params
        } catch {
            $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            $retryable = $status -in 400, 404 -and $_.ErrorDetails.Message -match "does not exist|not found|Request_ResourceNotFound|NoSuchPrincipal|InvalidPrincipal"
            if ($i -lt $Attempts -and $retryable) {
                Start-Sleep -Seconds (5 * $i)
                continue
            }
            throw
        }
    }
}

# ---------------------------------------------------------------------------------------------
Write-Step "Connecting to Microsoft Graph (tenant $TenantId)"
Import-Module Microsoft.Graph.Authentication -MinimumVersion 2.0.0
$scopes = @("Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All", "DelegatedPermissionGrant.ReadWrite.All")
if ($Sites.Count -gt 0) { $scopes += "Sites.FullControl.All" }
Connect-MgGraph -TenantId $TenantId -Scopes $scopes -NoWelcome
$ctx = Get-MgContext
$tenantGuid = $ctx.TenantId
Write-Done "Signed in as $($ctx.Account) to tenant $tenantGuid"

if ($Sites.Count -gt 0 -and $GraphPermission -ne "Sites.Selected") {
    throw "-Sites is only meaningful with -GraphPermission Sites.Selected"
}

$existing = (Invoke-Graph -Uri "applications?`$filter=tags/any(t:t eq '$AppTag')").value
$isNew = -not $existing

Write-Host ""
Write-Host "Plan:" -ForegroundColor Yellow
Write-Host "  App            : $DisplayName  ($(if ($isNew) { 'CREATE' } else { "UPDATE existing $($existing[0].appId)" }))"
Write-Host "  Graph access   : $GraphPermission (application permission, admin consent)"
Write-Host "  Exposed API    : api://<client-id>/$ScopeValue  + app role $AppRoleValue"
Write-Host "  Restrict users : $(if ($AllowedGroupId) { "group $AllowedGroupId (assignment required)" } else { 'no (email-domain allowlist in the server still applies)' })"
Write-Host "  Site grants    : $(if ($Sites.Count) { $Sites -join ', ' } else { 'none' })"
Write-Host "  Client secret  : $(if ($isNew -or $NewSecret) { "new, valid $SecretLifetimeMonths months (copied to clipboard)" } else { 'unchanged' })"
if (-not $Force) {
    $answer = Read-Host "`nProceed? (y/N)"
    if ($answer -notmatch '^(y|yes)$') { Write-Host "Aborted."; return }
}

# ---------------------------------------------------------------------------------------------
Write-Step "Microsoft Graph permission $GraphPermission"
$graphSp = Invoke-Graph -Uri "servicePrincipals(appId='$GraphAppId')"
$graphRole = $graphSp.appRoles | Where-Object { $_.value -eq $GraphPermission -and $_.allowedMemberTypes -contains "Application" }
if (-not $graphRole) { throw "Graph app role $GraphPermission not found" }
Write-Done "role id $($graphRole.id)"

# ---------------------------------------------------------------------------------------------
Write-Step "App registration"
if ($isNew) {
    $body = @{
        displayName            = $DisplayName
        signInAudience         = "AzureADMyOrg"
        tags                   = @($AppTag)
        notes                  = "MCP server exposing SharePoint Online to Claude. Managed by scripts/entra/register-app.ps1 in github.com/anika-tech-solution-ltd/mcp-sharepoint."
        isFallbackPublicClient = $true   # device-code sign-in for scripts/get_token.py
        api                    = @{
            requestedAccessTokenVersion = 2
            oauth2PermissionScopes      = @(@{
                    id                      = [guid]::NewGuid().ToString()
                    value                   = $ScopeValue
                    type                    = "User"
                    isEnabled               = $true
                    adminConsentDisplayName = "Access the SharePoint MCP server"
                    adminConsentDescription = "Allows the app to call the SharePoint MCP server on behalf of the signed-in user."
                    userConsentDisplayName  = "Access the SharePoint MCP server"
                    userConsentDescription  = "Allows the app to call the SharePoint MCP server on your behalf."
                })
        }
        appRoles               = @(@{
                id                 = [guid]::NewGuid().ToString()
                value              = $AppRoleValue
                displayName        = "MCP Access"
                description        = "Allows an automation app to call the SharePoint MCP server with app-only tokens."
                allowedMemberTypes = @("Application")
                isEnabled          = $true
            })
        requiredResourceAccess = @(@{
                resourceAppId  = $GraphAppId
                resourceAccess = @(@{ id = $graphRole.id; type = "Role" })
            })
    }
    $app = Invoke-Graph -Method POST -Uri "applications" -Body $body
    Write-Done "created: client id $($app.appId)"
} else {
    $app = $existing[0]
    Write-Skip "exists: client id $($app.appId)"
    # Make sure the Graph permission is declared (e.g. switching Sites.Selected -> Sites.Read.All)
    $declared = @($app.requiredResourceAccess | Where-Object { $_.resourceAppId -eq $GraphAppId } |
        ForEach-Object { $_.resourceAccess } | Where-Object { $_.id -eq $graphRole.id })
    if (-not $declared) {
        $rra = @($app.requiredResourceAccess | Where-Object { $_.resourceAppId -ne $GraphAppId })
        $graphEntry = $app.requiredResourceAccess | Where-Object { $_.resourceAppId -eq $GraphAppId }
        $access = @(if ($graphEntry) { $graphEntry.resourceAccess }) + @(@{ id = $graphRole.id; type = "Role" })
        $rra += @{ resourceAppId = $GraphAppId; resourceAccess = $access }
        Invoke-Graph -Method PATCH -Uri "applications/$($app.id)" -Body @{ requiredResourceAccess = $rra } | Out-Null
        Write-Done "added $GraphPermission to declared permissions"
    }
}
$appId = $app.appId
$appIdUri = "api://$appId"

# ---------------------------------------------------------------------------------------------
Write-Step "Application ID URI"
if ($app.identifierUris -contains $appIdUri) {
    Write-Skip "$appIdUri already set"
} else {
    Invoke-Graph -Method PATCH -Uri "applications/$($app.id)" -Body @{ identifierUris = @($appIdUri) } | Out-Null
    Write-Done "set $appIdUri"
}

# ---------------------------------------------------------------------------------------------
Write-Step "Service principal (enterprise application)"
$sp = (Invoke-Graph -Uri "servicePrincipals?`$filter=appId eq '$appId'").value | Select-Object -First 1
if (-not $sp) {
    $sp = Invoke-Graph -Method POST -Uri "servicePrincipals" -Body @{
        appId = $appId
        tags  = @("WindowsAzureActiveDirectoryIntegratedApp", $AppTag)
    }
    Write-Done "created $($sp.id)"
} else {
    Write-Skip "exists $($sp.id)"
}

# ---------------------------------------------------------------------------------------------
Write-Step "Admin consent: Graph $GraphPermission (application)"
$assignments = (Invoke-Graph -Uri "servicePrincipals/$($sp.id)/appRoleAssignments").value
if ($assignments | Where-Object { $_.appRoleId -eq $graphRole.id -and $_.resourceId -eq $graphSp.id }) {
    Write-Skip "already granted"
} else {
    Invoke-Graph -Method POST -Uri "servicePrincipals/$($sp.id)/appRoleAssignments" -Body @{
        principalId = $sp.id; resourceId = $graphSp.id; appRoleId = $graphRole.id
    } | Out-Null
    Write-Done "granted"
}

Write-Step "Admin consent: $ScopeValue (so get_token.py / the test console need no per-user consent)"
$grant = (Invoke-Graph -Uri "oauth2PermissionGrants?`$filter=clientId eq '$($sp.id)' and resourceId eq '$($sp.id)'").value | Select-Object -First 1
if ($grant -and ($grant.scope -split " ") -contains $ScopeValue) {
    Write-Skip "already granted"
} elseif ($grant) {
    Invoke-Graph -Method PATCH -Uri "oauth2PermissionGrants/$($grant.id)" -Body @{ scope = "$($grant.scope) $ScopeValue".Trim() } | Out-Null
    Write-Done "added to existing grant"
} else {
    Invoke-Graph -Method POST -Uri "oauth2PermissionGrants" -Body @{
        clientId = $sp.id; consentType = "AllPrincipals"; resourceId = $sp.id; scope = $ScopeValue
    } | Out-Null
    Write-Done "granted"
}

# ---------------------------------------------------------------------------------------------
if ($AllowedGroupId) {
    Write-Step "Restricting sign-in to group $AllowedGroupId"
    if (-not $sp.appRoleAssignmentRequired) {
        Invoke-Graph -Method PATCH -Uri "servicePrincipals/$($sp.id)" -Body @{ appRoleAssignmentRequired = $true } | Out-Null
        Write-Done "assignment required = yes"
    }
    $groupAssigned = (Invoke-Graph -Uri "servicePrincipals/$($sp.id)/appRoleAssignedTo").value |
        Where-Object { $_.principalId -eq $AllowedGroupId }
    if ($groupAssigned) {
        Write-Skip "group already assigned"
    } else {
        Invoke-Graph -Method POST -Uri "groups/$AllowedGroupId/appRoleAssignments" -Body @{
            principalId = $AllowedGroupId; resourceId = $sp.id; appRoleId = $DefaultAccessRoleId
        } | Out-Null
        Write-Done "group assigned"
    }
}

# ---------------------------------------------------------------------------------------------
foreach ($siteUrl in $Sites) {
    Write-Step "Sites.Selected read grant: $siteUrl"
    $uri = [Uri]$siteUrl
    $path = $uri.AbsolutePath.TrimEnd("/")
    $site = if ($path) { Invoke-Graph -Uri "sites/$($uri.Host):$path" } else { Invoke-Graph -Uri "sites/$($uri.Host)" }
    $perms = (Invoke-Graph -Uri "sites/$($site.id)/permissions").value
    $already = $perms | Where-Object {
        $ids = @($_.grantedToIdentitiesV2 + $_.grantedToIdentities | Where-Object { $_ } | ForEach-Object { $_.application.id })
        $ids -contains $appId
    }
    if ($already) {
        Write-Skip "already granted ($($already.roles -join ','))"
    } else {
        Invoke-Graph -Method POST -Uri "sites/$($site.id)/permissions" -Body @{
            roles               = @("read")
            grantedToIdentities = @(@{ application = @{ id = $appId; displayName = $DisplayName } })
        } | Out-Null
        Write-Done "read granted on $($site.webUrl)"
    }
}

# ---------------------------------------------------------------------------------------------
$secretInfo = $null
if ($isNew -or $NewSecret) {
    Write-Step "Client secret"
    $end = (Get-Date).ToUniversalTime().AddMonths($SecretLifetimeMonths)
    $cred = Invoke-Graph -Method POST -Uri "applications/$($app.id)/addPassword" -Body @{
        passwordCredential = @{ displayName = "cloud-run $(Get-Date -Format yyyy-MM-dd)"; endDateTime = $end.ToString("o") }
    }
    Set-Clipboard -Value $cred.secretText
    $secretInfo = @{ keyId = $cred.keyId; expires = $end.ToString("yyyy-MM-dd") }
    Write-Done "created (key id $($cred.keyId), expires $($secretInfo.expires))"
    Write-Host "    The secret VALUE is on your clipboard. It is not shown or saved anywhere." -ForegroundColor Yellow
    Write-Host "    Paste it when scripts/gcp/setup.sh asks for 'Graph client secret value', then clear the clipboard." -ForegroundColor Yellow
    Remove-Variable cred
}

# ---------------------------------------------------------------------------------------------
$summary = [ordered]@{
    displayName        = $DisplayName
    tenantId           = $tenantGuid
    clientId           = $appId
    applicationObjectId = $app.id
    servicePrincipalId = $sp.id
    applicationIdUri   = $appIdUri
    scope              = "$appIdUri/$ScopeValue"
    appRole            = $AppRoleValue
    graphPermission    = $GraphPermission
    secret             = $secretInfo
    updated            = (Get-Date).ToString("o")
}
$summary | ConvertTo-Json -Depth 5 | Set-Content -Path $OutFile -Encoding utf8

Write-Step "Done"
Write-Host @"

  Tenant id   : $tenantGuid
  Client id   : $appId
  API (aud)   : $appIdUri
  Scope       : $appIdUri/$ScopeValue

  Non-secret summary written to scripts/entra/registration.json (git-ignored).

  scripts/gcp/config.env:
    TENANT_ID=$tenantGuid
    AUTH_AUDIENCE=$appIdUri
    AUTH_SCOPE=$ScopeValue

  Secret Manager (scripts/gcp/setup.sh prompts for these):
    Graph app (client) id     : $appId
    Graph client secret value : <on your clipboard$(if (-not $secretInfo) { ' - no new secret this run' })>

  Get a test token:
    python scripts/get_token.py --tenant $tenantGuid --client-id $appId --scope $appIdUri/$ScopeValue --out token.txt
"@
