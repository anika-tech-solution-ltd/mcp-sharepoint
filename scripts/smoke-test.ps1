# Read-only smoke test against a deployed server (run after every deploy).
# Usage: .\scripts\smoke-test.ps1 -Url https://mcp-sharepoint-xxxx.run.app [-TokenFile token.txt] [-Site <url>]
param(
    [Parameter(Mandatory = $true)][string]$Url,
    [string]$TokenFile = "token.txt",
    [string]$Site = ""
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }

$env:MCPSP_LIVE_URL = $Url
if (Test-Path $TokenFile) { $env:MCPSP_LIVE_TOKEN = (Get-Content $TokenFile -Raw).Trim() }
else { Write-Warning "No token file '$TokenFile' - only unauthenticated checks will run. Create one with scripts/get_token.py --out $TokenFile" }
if ($Site) { $env:MCPSP_LIVE_SITE = $Site }
try {
    & $py -m pytest -m live tests/live -v -s
    $code = $LASTEXITCODE
} finally {
    Remove-Item Env:MCPSP_LIVE_URL, Env:MCPSP_LIVE_TOKEN, Env:MCPSP_LIVE_SITE -ErrorAction SilentlyContinue
}
exit $code
