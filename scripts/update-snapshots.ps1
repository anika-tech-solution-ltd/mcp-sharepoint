# Regenerate the MCP tool contract snapshot after an INTENTIONAL tool change.
# Review the diff (git diff tests/regression/snapshots) and commit it with the code change.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
$env:MCPSP_UPDATE_SNAPSHOTS = "1"
try { & $py -m pytest tests/regression/test_tool_contract.py -q } finally { Remove-Item Env:MCPSP_UPDATE_SNAPSHOTS }
git --no-pager diff --stat -- tests/regression/snapshots
