<#
.SYNOPSIS
    Registers the WRITE app, used by the MCP server's registration_* and list write tools and by the
    onboarding worker. Separate from the MCP server's read app.

.DESCRIPTION
    Creates or updates the app "AnikaTech MCP Registration" (found again by its tag, so re-running is safe):

      Microsoft Graph (application) : User.Invite.All  - invite guests
                                      User.Read.All    - find an existing guest by email
                                      Sites.Selected   - list items via Graph, only on granted sites
      SharePoint (application)      : Sites.Selected   - plus fullcontrol on -SiteUrls ONLY,
                                                          needed to change their Visitors group
      Site grants                   : fullcontrol on -SiteUrls (catalog + course sites)
                                      write on -ListSiteUrls (sites whose lists the tools write to:
                                      add/edit/delete items; no permission or site changes)
      Directory role                : Guest Inviter    - invitations keep working when tenant settings
                                                          limit invitations to admins and guest inviters
      Credential                    : a certificate (SharePoint REST app-only does not accept secrets)

    Re-run with more -SiteUrls when a new course site is created; existing grants are kept and never
    lowered (a site already at fullcontrol stays there). The client id is saved, with no secrets, to
    scripts/entra/registration-write.json (git-ignored).

    The certificate's private key is generated locally and written ONCE to -PemOut (key + certificate, PEM).
    Upload it with scripts/gcp/setup.sh, then delete the file. Only the public certificate is
    sent to Entra. A new certificate REPLACES the app's existing ones, so redeploy straight after -NewCertificate.

    Run as a Global Administrator (or Privileged Role Administrator + SharePoint Administrator).

.EXAMPLE
    .\scripts\entra\register-write-app.ps1 -TenantId anikatech.onmicrosoft.com `
        -SiteUrls https://anikatech.sharepoint.com/sites/CourseCatalog `
        -ListSiteUrls https://anikatech.sharepoint.com/sites/AnikaTechAcademy
#>
param(
    [Parameter(Mandatory = $true)][string]$TenantId,
    # First = the catalog site every learner gets; then course sites.
    [Parameter(Mandatory = $true)][string[]]$SiteUrls,
    # Sites whose lists the MCP list write tools may change (Sites.Selected "write").
    [string[]]$ListSiteUrls = @(),
    [string]$DisplayName = "AnikaTech MCP Registration",
    [string]$PemOut = (Join-Path $PSScriptRoot "registration-cert.pem"),
    [switch]$NewCertificate,
    [ValidateRange(1, 24)][int]$CertificateLifetimeMonths = 12,
    [switch]$Force
)
$ErrorActionPreference = "Stop"

$AppTag = "anikatech-mcp-registration"
$GuestInviterRoleTemplateId = "95e79109-95c0-4d8e-aee3-d01accf2d47b"
$GraphAppId = "00000003-0000-0000-c000-000000000000"
$SharePointAppId = "00000003-0000-0ff1-ce00-000000000000"
$Wanted = @(
    @{ Resource = $GraphAppId; Name = "Microsoft Graph"; Role = "User.Invite.All" },
    @{ Resource = $GraphAppId; Name = "Microsoft Graph"; Role = "User.Read.All" },
    @{ Resource = $GraphAppId; Name = "Microsoft Graph"; Role = "Sites.Selected" },
    @{ Resource = $SharePointAppId; Name = "SharePoint"; Role = "Sites.Selected" }
)

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Write-Done([string]$Text) { Write-Host "    $Text" -ForegroundColor Green }
function Write-Skip([string]$Text) { Write-Host "    $Text" -ForegroundColor DarkGray }

function Invoke-Graph {
    # Retries cover Entra replication delays right after creating objects.
    param([string]$Method = "GET", [string]$Uri, $Body = $null, [int]$Attempts = 6)
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            $params = @{ Method = $Method; Uri = "https://graph.microsoft.com/v1.0/$Uri"; OutputType = "PSObject" }
            if ($null -ne $Body) { $params.Body = ($Body | ConvertTo-Json -Depth 10); $params.ContentType = "application/json" }
            return Invoke-MgGraphRequest @params
        } catch {
            $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            $retryable = $status -in 400, 404 -and $_.ErrorDetails.Message -match "does not exist|not found|Request_ResourceNotFound|NoSuchPrincipal|InvalidPrincipal"
            if ($i -lt $Attempts -and $retryable) { Start-Sleep -Seconds (5 * $i); continue }
            throw
        }
    }
}

function Split-Urls($Urls) { @($Urls | ForEach-Object { $_ -split "," } | ForEach-Object { $_.Trim().TrimEnd("/") } | Where-Object { $_ } | Select-Object -Unique) }
$SiteUrls = Split-Urls $SiteUrls
$ListSiteUrls = Split-Urls $ListSiteUrls
# Site -> wanted role. fullcontrol wins when a site is in both lists.
$RoleRank = @{ read = 1; write = 2; manage = 3; fullcontrol = 4 }
$SiteGrants = [ordered]@{}
foreach ($u in $ListSiteUrls) { $SiteGrants[$u.ToLower()] = @{ Url = $u; Role = "write" } }
foreach ($u in $SiteUrls) { $SiteGrants[$u.ToLower()] = @{ Url = $u; Role = "fullcontrol" } }
foreach ($u in @($SiteUrls) + @($ListSiteUrls)) {
    $site = [Uri]$u
    if ($site.Scheme -ne "https" -or $site.Host -notlike "*.sharepoint.com" -or $site.AbsolutePath.TrimEnd("/") -eq "") {
        throw "Site URLs must be https://<tenant>.sharepoint.com/sites/<name>: $u"
    }
}

# ---------------------------------------------------------------------------------------------
Write-Step "Connecting to Microsoft Graph (tenant $TenantId)"
Import-Module Microsoft.Graph.Authentication -MinimumVersion 2.0.0
Connect-MgGraph -TenantId $TenantId -NoWelcome -Scopes @(
    "Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All", "Sites.FullControl.All",
    "RoleManagement.ReadWrite.Directory")
$ctx = Get-MgContext
Write-Done "Signed in as $($ctx.Account) to tenant $($ctx.TenantId)"

$existing = (Invoke-Graph -Uri "applications?`$filter=tags/any(t:t eq '$AppTag')").value
$isNew = -not $existing
$makeCert = $isNew -or $NewCertificate

Write-Host ""
Write-Host "Plan:" -ForegroundColor Yellow
Write-Host "  App          : $DisplayName ($(if ($isNew) { 'CREATE' } else { "UPDATE existing $($existing[0].appId)" }))"
Write-Host "  Permissions  : $(($Wanted | ForEach-Object { "$($_.Name) $($_.Role)" }) -join ', ') (admin consent)"
Write-Host "  Site access  : $(($SiteGrants.Values | ForEach-Object { "$($_.Role) on $($_.Url)" }) -join '; ') (no other sites)"
Write-Host "  Directory    : Guest Inviter role"
Write-Host "  Certificate  : $(if ($makeCert) { "NEW, valid $CertificateLifetimeMonths months -> $PemOut$(if (-not $isNew) { ' (replaces current)' })" } else { 'unchanged' })"
if (-not $Force) {
    if ((Read-Host "`nProceed? (y/N)") -notmatch '^(y|yes)$') { Write-Host "Aborted."; return }
}

# ---------------------------------------------------------------------------------------------
Write-Step "Resolving permission ids"
$resourceSps = @{}
foreach ($w in $Wanted) {
    if (-not $resourceSps[$w.Resource]) { $resourceSps[$w.Resource] = Invoke-Graph -Uri "servicePrincipals(appId='$($w.Resource)')" }
    $role = $resourceSps[$w.Resource].appRoles | Where-Object { $_.value -eq $w.Role -and $_.allowedMemberTypes -contains "Application" }
    if (-not $role) { throw "$($w.Name) application permission $($w.Role) not found" }
    $w.RoleId = $role.id
    $w.ResourceSpId = $resourceSps[$w.Resource].id
    Write-Done "$($w.Name) $($w.Role) = $($role.id)"
}
$requiredResourceAccess = @($Wanted | Group-Object { $_.Resource } | ForEach-Object {
        @{ resourceAppId = $_.Name; resourceAccess = @($_.Group | ForEach-Object { @{ id = $_.RoleId; type = "Role" } }) }
    })

# ---------------------------------------------------------------------------------------------
Write-Step "App registration"
if ($isNew) {
    $app = Invoke-Graph -Method POST -Uri "applications" -Body @{
        displayName            = $DisplayName
        signInAudience         = "AzureADMyOrg"
        tags                   = @($AppTag)
        notes                  = "Write identity for guest registration (MCP server registration tools + onboarding worker). Managed by scripts/entra/register-write-app.ps1 in github.com/anika-tech-solution-ltd/mcp-sharepoint."
        requiredResourceAccess = $requiredResourceAccess
    }
    Write-Done "created: client id $($app.appId)"
} else {
    $app = $existing[0]
    Invoke-Graph -Method PATCH -Uri "applications/$($app.id)" -Body @{ requiredResourceAccess = $requiredResourceAccess } | Out-Null
    Write-Skip "exists: client id $($app.appId) (declared permissions reset to the list above)"
}
$appId = $app.appId

Write-Step "Service principal"
$sp = (Invoke-Graph -Uri "servicePrincipals?`$filter=appId eq '$appId'").value | Select-Object -First 1
if (-not $sp) {
    $sp = Invoke-Graph -Method POST -Uri "servicePrincipals" -Body @{ appId = $appId; tags = @("WindowsAzureActiveDirectoryIntegratedApp", $AppTag) }
    Write-Done "created $($sp.id)"
} else { Write-Skip "exists $($sp.id)" }

Write-Step "Admin consent"
$assigned = @((Invoke-Graph -Uri "servicePrincipals/$($sp.id)/appRoleAssignments").value)
foreach ($w in $Wanted) {
    if ($assigned | Where-Object { $_.appRoleId -eq $w.RoleId -and $_.resourceId -eq $w.ResourceSpId }) {
        Write-Skip "$($w.Name) $($w.Role) already granted"
    } else {
        Invoke-Graph -Method POST -Uri "servicePrincipals/$($sp.id)/appRoleAssignments" -Body @{
            principalId = $sp.id; resourceId = $w.ResourceSpId; appRoleId = $w.RoleId
        } | Out-Null
        Write-Done "$($w.Name) $($w.Role) granted"
    }
}
# Anything else consented to this app (e.g. added by hand) is more than it needs.
$extra = $assigned | Where-Object { $a = $_; -not ($Wanted | Where-Object { $_.RoleId -eq $a.appRoleId -and $_.ResourceSpId -eq $a.resourceId }) }
foreach ($e in $extra) { Write-Host "    WARNING: extra permission consented ($($e.resourceDisplayName) $($e.appRoleId)) - remove it" -ForegroundColor Yellow }

# ---------------------------------------------------------------------------------------------
Write-Step "Directory role: Guest Inviter"
$roleAssignments = @((Invoke-Graph -Uri "roleManagement/directory/roleAssignments?`$filter=principalId eq '$($sp.id)'").value)
if ($roleAssignments | Where-Object { $_.roleDefinitionId -eq $GuestInviterRoleTemplateId }) {
    Write-Skip "already assigned"
} else {
    Invoke-Graph -Method POST -Uri "roleManagement/directory/roleAssignments" -Body @{
        principalId = $sp.id; roleDefinitionId = $GuestInviterRoleTemplateId; directoryScopeId = "/"
    } | Out-Null
    Write-Done "assigned"
}

foreach ($g in $SiteGrants.Values) {
    $siteUrl = $g.Url; $want = $g.Role
    Write-Step "Site grant: $want on $siteUrl"
    $site = [Uri]$siteUrl
    $siteObj = Invoke-Graph -Uri "sites/$($site.Host):$($site.AbsolutePath.TrimEnd('/'))"
    $perms = @((Invoke-Graph -Uri "sites/$($siteObj.id)/permissions").value)
    $mine = $perms | Where-Object {
        @($_.grantedToIdentitiesV2 + $_.grantedToIdentities | Where-Object { $_ } | ForEach-Object { $_.application.id }) -contains $appId
    } | Select-Object -First 1
    $haveRank = if ($mine) { ($mine.roles | ForEach-Object { $RoleRank["$_"] } | Measure-Object -Maximum).Maximum } else { 0 }
    if ($mine -and $haveRank -ge $RoleRank[$want]) {
        Write-Skip "already granted ($($mine.roles -join ','))"
    } elseif ($mine) {
        Invoke-Graph -Method PATCH -Uri "sites/$($siteObj.id)/permissions/$($mine.id)" -Body @{ roles = @($want) } | Out-Null
        Write-Done "upgraded $($mine.roles -join ',') -> $want"
    } else {
        Invoke-Graph -Method POST -Uri "sites/$($siteObj.id)/permissions" -Body @{
            roles = @($want); grantedToIdentities = @(@{ application = @{ id = $appId; displayName = $DisplayName } })
        } | Out-Null
        Write-Done "granted $want on $($siteObj.webUrl)"
    }
}

# ---------------------------------------------------------------------------------------------
$certInfo = $null
if ($makeCert) {
    Write-Step "Certificate"
    if (Test-Path $PemOut) { throw "$PemOut already exists - upload or delete it first (it holds a private key)" }
    $rsa = [System.Security.Cryptography.RSA]::Create(2048)
    $req = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
        "CN=$DisplayName", $rsa, [System.Security.Cryptography.HashAlgorithmName]::SHA256,
        [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $now = [DateTimeOffset]::UtcNow
    $cert = $req.CreateSelfSigned($now.AddMinutes(-5), $now.AddMonths($CertificateLifetimeMonths))
    Invoke-Graph -Method PATCH -Uri "applications/$($app.id)" -Body @{
        keyCredentials = @(@{
                type = "AsymmetricX509Cert"; usage = "Verify"; displayName = "cloud-run $(Get-Date -Format yyyy-MM-dd)"
                key  = [Convert]::ToBase64String($cert.RawData)
            })
    } | Out-Null
    $pem = $rsa.ExportPkcs8PrivateKeyPem() + "`n" + $cert.ExportCertificatePem() + "`n"
    [IO.File]::WriteAllText($PemOut, $pem)
    if (-not $IsWindows) { chmod 600 $PemOut }
    Remove-Variable pem, rsa
    $certInfo = @{ thumbprint = $cert.Thumbprint; expires = $cert.NotAfter.ToString("yyyy-MM-dd") }
    Write-Done "uploaded (SHA-1 thumbprint $($cert.Thumbprint), expires $($certInfo.expires))"
    Write-Host "    Private key + certificate written to $PemOut" -ForegroundColor Yellow
}

# ---------------------------------------------------------------------------------------------
[ordered]@{
    displayName  = $DisplayName
    tenantId     = $ctx.TenantId
    clientId     = $appId
    servicePrincipalId = $sp.id
    fullControlSites = @($SiteUrls)
    listWriteSites   = @($ListSiteUrls)
    certificate  = $certInfo
    updated      = (Get-Date).ToString("o")
} | ConvertTo-Json -Depth 5 | Set-Content -Path (Join-Path $PSScriptRoot "registration-write.json") -Encoding utf8

Write-Host ""
Write-Host "Done." -ForegroundColor Green
$catalog = $SiteUrls[0]
$others = ($SiteUrls | Select-Object -Skip 1) -join ","
Write-Host @"

Registration (write) app
  Tenant id  : $($ctx.TenantId)
  Client id  : $appId
  Sites      : $($SiteUrls -join ', ') (fullcontrol, to manage Visitors)
  List writes: $(if ($ListSiteUrls) { $ListSiteUrls -join ', ' } else { 'none' }) (write: list items)
  Saved to   : scripts/entra/registration-write.json (no secrets)

Add to scripts/gcp/config.env:
  REGISTRATION_CLIENT_ID=$appId
  REGISTRATION_CATALOG_SITE_URL=$catalog
  REGISTRATION_SITES=$others
  LIST_WRITE_SITES=$($ListSiteUrls -join ',')

Local run (.env), MCP server with registration tools:
  MCPSP_REGISTRATION_ENABLED=true
  MCPSP_REGISTRATION_CLIENT_ID=$appId
  MCPSP_REGISTRATION_CATALOG_SITE_URL=$catalog
  MCPSP_REGISTRATION_CLIENT_CERTIFICATE_FILE=$PemOut
  MCPSP_LIST_WRITE_ENABLED=$(if ($ListSiteUrls) { 'true' } else { 'false' })
  MCPSP_LIST_WRITE_SITES=$($ListSiteUrls -join ',')

Next:
  1. scripts/gcp/setup.sh   (stores $PemOut in Secret Manager)
  2. Delete $PemOut
  3. scripts/gcp/deploy.sh
"@
if ($certInfo) { Write-Host "Put a reminder in the calendar to renew the certificate before $($certInfo.expires) (-NewCertificate)." -ForegroundColor Yellow }
