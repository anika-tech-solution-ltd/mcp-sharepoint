<#
.SYNOPSIS
    Checks the app registration works the way the MCP server will use it: app-only
    (client id + secret) sign-in to Microsoft Graph, then read SharePoint. Read-only.

.DESCRIPTION
    1. Signs in with client credentials (the secret is prompted for, never echoed or stored)
    2. Shows the application permissions in the token (expect Sites.Selected or Sites.Read.All)
    3. Searches sites, reads one site, its lists and a few items

    With Sites.Selected, pass -SiteUrl for a site you granted - site search may return nothing.

.EXAMPLE
    .\scripts\entra\test-app.ps1 -TenantId <tenant-id> -ClientId <client-id> `
        -SiteUrl https://<tenant>.sharepoint.com/sites/hr
#>
param(
    [Parameter(Mandatory = $true)][string]$TenantId,
    [Parameter(Mandatory = $true)][string]$ClientId,
    [string]$SiteUrl = ""
)
$ErrorActionPreference = "Stop"
Import-Module Microsoft.Graph.Authentication -MinimumVersion 2.0.0

$results = [System.Collections.Generic.List[object]]::new()
function Test-Step([string]$Name, [scriptblock]$Block) {
    try {
        $detail = & $Block
        $results.Add([pscustomobject]@{ Check = $Name; Result = "PASS"; Detail = $detail })
        Write-Host "PASS  $Name" -ForegroundColor Green
        if ($detail) { Write-Host "      $detail" -ForegroundColor DarkGray }
        return $true
    } catch {
        $msg = ($_.ErrorDetails.Message, $_.Exception.Message | Where-Object { $_ } | Select-Object -First 1)
        $results.Add([pscustomobject]@{ Check = $Name; Result = "FAIL"; Detail = $msg })
        Write-Host "FAIL  $Name" -ForegroundColor Red
        Write-Host "      $msg" -ForegroundColor Red
        return $false
    }
}
function Get-Graph([string]$Path) {
    Invoke-MgGraphRequest -Method GET -Uri "https://graph.microsoft.com/v1.0/$Path" -OutputType PSObject
}

$secret = Read-Host -AsSecureString "Client secret for $ClientId"
$credential = [pscredential]::new($ClientId, $secret)

$ok = Test-Step "App-only sign-in to Microsoft Graph" {
    Connect-MgGraph -TenantId $TenantId -ClientSecretCredential $credential -NoWelcome
    "tenant $((Get-MgContext).TenantId)"
}
if (-not $ok) {
    Write-Host "`nHint: AADSTS7000215 = wrong secret value (use the Value, not the Secret ID); AADSTS700016 = wrong client id/tenant." -ForegroundColor Yellow
    return
}

try {
    Test-Step "Token carries a SharePoint application permission" {
        $roles = @((Get-MgContext).Scopes)
        if (-not ($roles | Where-Object { $_ -in "Sites.Selected", "Sites.Read.All", "Sites.ReadWrite.All" })) {
            throw "No Sites.* role in token (roles: $($roles -join ', ')). Grant admin consent on API permissions."
        }
        "roles: $($roles -join ', ')"
    } | Out-Null

    $site = $null
    Test-Step "Site search (sites?search=*)" {
        $found = @((Get-Graph "sites?search=*&`$top=5").value)
        if (-not $SiteUrl -and $found.Count -eq 0) { throw "No sites returned. With Sites.Selected, grant a site and pass -SiteUrl." }
        if (-not $SiteUrl) { $script:site = $found[0] }
        "$($found.Count) site(s): $(($found | ForEach-Object webUrl) -join ', ')"
    } | Out-Null

    if ($SiteUrl) {
        Test-Step "Read site $SiteUrl" {
            $u = [Uri]$SiteUrl
            $path = $u.AbsolutePath.TrimEnd("/")
            $script:site = if ($path) { Get-Graph "sites/$($u.Host):$path" } else { Get-Graph "sites/$($u.Host)" }
            "$($script:site.displayName) ($($script:site.id))"
        } | Out-Null
    }

    if ($site) {
        $list = $null
        Test-Step "Read lists in '$($site.displayName)'" {
            $lists = @((Get-Graph "sites/$($site.id)/lists?`$top=20&`$select=id,displayName,list").value |
                Where-Object { -not $_.list.hidden })
            if ($lists.Count -eq 0) { throw "No visible lists" }
            $script:list = $lists[0]
            ($lists | ForEach-Object displayName) -join ", "
        } | Out-Null

        if ($list) {
            Test-Step "Read items in '$($list.displayName)'" {
                $items = @((Get-Graph "sites/$($site.id)/lists/$($list.id)/items?`$top=3&`$expand=fields").value)
                "$($items.Count) item(s): $(($items | ForEach-Object { $_.fields.Title ?? $_.fields.FileLeafRef }) -join ', ')"
            } | Out-Null
        }
    }
} finally {
    Disconnect-MgGraph | Out-Null
    Remove-Variable secret, credential -ErrorAction SilentlyContinue
}

$failed = @($results | Where-Object Result -eq "FAIL").Count
Write-Host ""
if ($failed) {
    Write-Host "$failed check(s) failed." -ForegroundColor Red
    Write-Host "403 accessDenied on a site = the app has no grant there (Sites.Selected) or consent is missing." -ForegroundColor Yellow
    exit 1
}
Write-Host "All checks passed - the app can read SharePoint the way the MCP server will." -ForegroundColor Green
