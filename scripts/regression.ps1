# Run the regression pack and write a JUnit report to reports/regression.xml.
# Run before every merge and after adding any functionality. See docs/TESTING.md.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
New-Item -ItemType Directory -Force reports | Out-Null
& $py -m pytest -m regression -v --junitxml=reports/regression.xml
exit $LASTEXITCODE
