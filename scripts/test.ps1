# Full local quality gate: lint, format check, unit + integration tests with coverage, regression pack.
# Usage: .\scripts\test.ps1            (everything)
#        .\scripts\test.ps1 -Quick     (unit tests only)
param([switch]$Quick)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }

function Invoke-Step([string]$Name, [scriptblock]$Block) {
    Write-Host "`n==> $Name" -ForegroundColor Cyan
    & $Block
    if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $Name" -ForegroundColor Red; exit $LASTEXITCODE }
}

if ($Quick) {
    Invoke-Step "Unit tests" { & $py -m pytest -m unit -q }
    exit 0
}

Invoke-Step "Lint (ruff)" { & $py -m ruff check . }
Invoke-Step "Format check (ruff)" { & $py -m ruff format --check . }
Invoke-Step "Unit + integration tests (coverage gate 85%)" {
    & $py -m pytest -m "unit or integration" --cov --cov-report=term --cov-report=html:reports/coverage
}
Invoke-Step "Regression pack" { & "$PSScriptRoot\regression.ps1" }
Write-Host "`nAll checks passed." -ForegroundColor Green
