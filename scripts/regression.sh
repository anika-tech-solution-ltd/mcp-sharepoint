#!/usr/bin/env bash
# Run the regression pack and write a JUnit report to reports/regression.xml.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -n "${PYTHON:-}" ]; then PY="$PYTHON"
elif [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe   # Git Bash on Windows
else PY=python3; fi
mkdir -p reports
"$PY" -m pytest -m regression -v --junitxml=reports/regression.xml
