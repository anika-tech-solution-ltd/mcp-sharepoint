# Run the server locally with the fake SharePoint backend and the test console.
# Open http://127.0.0.1:8080/console/ afterwards. Uses .env if present.
param([int]$Port = 8080)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".venv")) {
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -e ".[dev]"
}
if (-not $env:MCPSP_ENABLE_CONSOLE) { $env:MCPSP_ENABLE_CONSOLE = "true" }
if (-not $env:MCPSP_ALLOWED_ORIGINS) { $env:MCPSP_ALLOWED_ORIGINS = "http://127.0.0.1:$Port,http://localhost:$Port" }
Write-Host "Test console: http://127.0.0.1:$Port/console/" -ForegroundColor Green
.venv\Scripts\mcp-sharepoint.exe serve --port $Port
