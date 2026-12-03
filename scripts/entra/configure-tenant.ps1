<#
.SYNOPSIS
    Applies the tenant-level settings for learner (guest) registration on Entra ID Free.

.DESCRIPTION
    Reads each setting, shows CURRENT -> TARGET, asks once, applies only what differs, then reads
    everything back to verify. Re-running is safe. Use -WhatIf to see the plan without changing anything.

    Entra ID (Microsoft Graph)
      1. Guest invitations          only admins and users in the Guest Inviter role (the registration
                                    app holds that role, so automated invitations keep working).
                                    Staff can no longer invite guests ad hoc. Use -AllowMemberInvites to keep that.
      2. Guest directory access     most restricted: guests cannot browse users and groups
      3. Email-verified self join   off: nobody joins the tenant just by verifying an email address
      4. Self-service sign-up flows off: guests only arrive through invitations
      5. Email one-time passcode    on for guests without a Microsoft/work account
      6. Security defaults          on: MFA registration for everyone (Authenticator), staff included

    SharePoint
      7. Tenant external sharing    raised to "existing guests only" ONLY if it is currently off
                                    (it is never lowered here: staff sharing may depend on it)
      8. Resharing by guests        off
      9. Managed sites (-SiteUrls)  "existing guests only", via PnP PowerShell if -PnPClientId is given,
                                    otherwise printed as a manual step

    Needs: Microsoft.Graph.Authentication; a Global Administrator (security defaults and SharePoint
    tenant settings need it).

.EXAMPLE
    .\scripts\entra\configure-tenant.ps1 -TenantId anikatech.onmicrosoft.com `
        -SiteUrls https://anikatech.sharepoint.com/sites/CourseCatalog -WhatIf
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$TenantId,
    [string[]]$SiteUrls = @(),
    [switch]$AllowMemberInvites,
    [switch]$SkipSecurityDefaults,
    [string]$PnPClientId = "",
    [switch]$WhatIf,
    [switch]$Force
)
$ErrorActionPreference = "Stop"
$RestrictedGuestRoleId = "2af84b1e-32c8-42b7-82bc-daa82404023b"   # "Guest user access is restricted to their own directory objects"
$GuestRoleNames = @{
    "a0b1b346-4d3e-4e8b-98f8-753987be4970" = "same as members"
    "10dae51f-b6af-4016-8d66-8c2a99b929b3" = "limited (default)"
    "2af84b1e-32c8-42b7-82bc-daa82404023b" = "restricted"
}

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Invoke-Graph([string]$Method = "GET", [string]$Uri, $Body = $null) {
    $params = @{ Method = $Method; Uri = "https://graph.microsoft.com/v1.0/$Uri"; OutputType = "PSObject" }
    if ($null -ne $Body) { $params.Body = ($Body | ConvertTo-Json -Depth 10); $params.ContentType = "application/json" }
    Invoke-MgGraphRequest @params
}

Write-Step "Connecting to Microsoft Graph (tenant $TenantId)"
Import-Module Microsoft.Graph.Authentication -MinimumVersion 2.0.0
Connect-MgGraph -TenantId $TenantId -NoWelcome -Scopes @(
    "Policy.Read.All", "Policy.ReadWrite.Authorization", "Policy.ReadWrite.AuthenticationMethod",
    "Policy.ReadWrite.AuthenticationFlows", "Policy.ReadWrite.ConditionalAccess", "SharePointTenantSettings.ReadWrite.All")
Write-Host "    Signed in as $((Get-MgContext).Account)" -ForegroundColor Green

# --- read current state ----------------------------------------------------------------------
function Get-State {
    [pscustomobject]@{
        Authz    = Invoke-Graph -Uri "policies/authorizationPolicy"
        Flows    = Invoke-Graph -Uri "policies/authenticationFlowsPolicy"
        EmailOtp = Invoke-Graph -Uri "policies/authenticationMethodsPolicy/authenticationMethodConfigurations/email"
        SecDef   = Invoke-Graph -Uri "policies/identitySecurityDefaultsEnforcementPolicy"
        Spo      = Invoke-Graph -Uri "admin/sharepoint/settings"
    }
}
$state = Get-State
$targetInvites = if ($AllowMemberInvites) { "adminsGuestInvitersAndAllMembers" } else { "adminsAndGuestInviters" }
$spoTarget = if ($state.Spo.sharingCapability -eq "disabled") { "existingExternalUserSharingOnly" } else { $state.Spo.sharingCapability }

$changes = [System.Collections.Generic.List[object]]::new()
function Add-Change($Name, $Current, $Target, [scriptblock]$Apply, $Note = "") {
    $changes.Add([pscustomobject]@{ Setting = $Name; Current = "$Current"; Target = "$Target"; Change = ("$Current" -ne "$Target"); Apply = $Apply; Note = $Note })
}
Add-Change "Guest invitations allowed from" $state.Authz.allowInvitesFrom $targetInvites {
    Invoke-Graph PATCH "policies/authorizationPolicy" @{ allowInvitesFrom = $targetInvites } | Out-Null }
Add-Change "Guest directory access" $GuestRoleNames["$($state.Authz.guestUserRoleId)"] $GuestRoleNames[$RestrictedGuestRoleId] {
    Invoke-Graph PATCH "policies/authorizationPolicy" @{ guestUserRoleId = $RestrictedGuestRoleId } | Out-Null }
Add-Change "Join tenant by verifying email" $state.Authz.allowEmailVerifiedUsersToJoinOrganization $false {
    Invoke-Graph PATCH "policies/authorizationPolicy" @{ allowEmailVerifiedUsersToJoinOrganization = $false } | Out-Null }
Add-Change "Guest self-service sign-up" $state.Flows.selfServiceSignUp.isEnabled $false {
    Invoke-Graph PATCH "policies/authenticationFlowsPolicy" @{ selfServiceSignUp = @{ isEnabled = $false } } | Out-Null }
Add-Change "Email one-time passcode for guests" $state.EmailOtp.allowExternalIdToUseEmailOtp "enabled" {
    Invoke-Graph PATCH "policies/authenticationMethodsPolicy/authenticationMethodConfigurations/email" @{
        "@odata.type" = "#microsoft.graph.emailAuthenticationMethodConfiguration"; allowExternalIdToUseEmailOtp = "enabled" } | Out-Null }
if (-not $SkipSecurityDefaults) {
    Add-Change "Security defaults (MFA for all)" $state.SecDef.isEnabled $true {
        Invoke-Graph PATCH "policies/identitySecurityDefaultsEnforcementPolicy" @{ isEnabled = $true } | Out-Null } `
        "everyone, staff included, must register Microsoft Authenticator (14-day grace period)"
}
Add-Change "SharePoint external sharing (tenant)" $state.Spo.sharingCapability $spoTarget {
    Invoke-Graph PATCH "admin/sharepoint/settings" @{ sharingCapability = $spoTarget } | Out-Null } `
    $(if ($spoTarget -ne "existingExternalUserSharingOnly" -and $state.Spo.sharingCapability -ne "disabled") { "left as is (already allows existing guests)" })
Add-Change "Guests can reshare" $state.Spo.isResharingByExternalUsersEnabled $false {
    Invoke-Graph PATCH "admin/sharepoint/settings" @{ isResharingByExternalUsersEnabled = $false } | Out-Null }

# --- plan --------------------------------------------------------------------------------------
Write-Step "Plan"
$changes | Format-Table @{ n = "Setting"; e = { $_.Setting } }, Current, Target,
    @{ n = "Action"; e = { if ($_.Change) { "CHANGE" } else { "ok" } } }, Note -AutoSize -Wrap | Out-Host
if ($SiteUrls) {
    Write-Host "  Sites set to 'existing guests only': $($SiteUrls -join ', ') $(if ($PnPClientId) { '(PnP)' } else { '(manual step, printed at the end)' })"
}
$todo = @($changes | Where-Object Change)
if ($WhatIf) { Write-Host "`n-WhatIf: nothing changed." -ForegroundColor Yellow; return }
if (-not $todo -and -not ($SiteUrls -and $PnPClientId)) { Write-Host "`nNothing to change." -ForegroundColor Green }
elseif (-not $Force) {
    if ((Read-Host "`nApply $($todo.Count) change(s)? (y/N)") -notmatch '^(y|yes)$') { Write-Host "Aborted."; return }
}

# --- apply ---------------------------------------------------------------------------------------
foreach ($c in $todo) {
    Write-Step $c.Setting
    try { & $c.Apply; Write-Host "    $($c.Current) -> $($c.Target)" -ForegroundColor Green }
    catch {
        $msg = $_.ErrorDetails.Message ?? $_.Exception.Message
        Write-Host "    FAILED: $msg" -ForegroundColor Red
        if ($c.Setting -like "Security defaults*" -and $msg -match "conditional access|ConditionalAccess") {
            Write-Host "    Conditional Access policies exist; security defaults cannot be on at the same time." -ForegroundColor Yellow
        }
    }
}

if ($SiteUrls -and $PnPClientId) {
    Write-Step "Site sharing: existing guests only"
    Import-Module PnP.PowerShell
    $adminUrl = "https://" + ([Uri]$SiteUrls[0]).Host.Replace(".sharepoint.com", "-admin.sharepoint.com")
    Connect-PnPOnline -Url $adminUrl -Interactive -ClientId $PnPClientId
    foreach ($u in $SiteUrls) {
        Set-PnPTenantSite -Identity $u -SharingCapability ExistingExternalUserSharingOnly
        Write-Host "    $u -> existing guests only" -ForegroundColor Green
    }
}

# --- verify ---------------------------------------------------------------------------------------
Write-Step "Verifying"
$after = Get-State
$checks = [ordered]@{
    "Guest invitations allowed from"      = $after.Authz.allowInvitesFrom -eq $targetInvites
    "Guest directory access restricted"   = $after.Authz.guestUserRoleId -eq $RestrictedGuestRoleId
    "Join by verifying email off"         = -not $after.Authz.allowEmailVerifiedUsersToJoinOrganization
    "Self-service sign-up off"            = -not $after.Flows.selfServiceSignUp.isEnabled
    "Email OTP for guests"                = $after.EmailOtp.allowExternalIdToUseEmailOtp -eq "enabled"
    "SharePoint allows existing guests"   = $after.Spo.sharingCapability -ne "disabled"
    "Guest resharing off"                 = -not $after.Spo.isResharingByExternalUsersEnabled
}
if (-not $SkipSecurityDefaults) { $checks["Security defaults on"] = [bool]$after.SecDef.isEnabled }
$bad = 0
foreach ($k in $checks.Keys) {
    if ($checks[$k]) { Write-Host "    PASS  $k" -ForegroundColor Green } else { Write-Host "    FAIL  $k" -ForegroundColor Red; $bad++ }
}

if ($SiteUrls -and -not $PnPClientId) {
    Write-Host @"

Manual step (SharePoint admin centre -> Sites -> Active sites -> <site> -> Sharing):
  set "Existing guests only" for: $($SiteUrls -join ', ')
  (or re-run with -PnPClientId <your PnP app id>)
"@ -ForegroundColor Yellow
}
Write-Host ""
if ($bad) { Write-Host "$bad setting(s) not as expected - see above." -ForegroundColor Red; exit 1 }
Write-Host "Tenant settings are in place." -ForegroundColor Green
