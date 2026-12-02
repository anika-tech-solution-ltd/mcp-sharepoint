#!/usr/bin/env bash
# Full local quality gate: lint, format check, unit + integration tests with coverage, regression pack.
# Usage: scripts/test.sh [--quick]
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -n "${PYTHON:-}" ]; then PY="$PYTHON"
elif [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe   # Git Bash on Windows
else PY=python3; fi

if [ "${1:-}" = "--quick" ]; then
  exec "$PY" -m pytest -m unit -q
fi

echo "==> Lint";           "$PY" -m ruff check .
echo "==> Format check";   "$PY" -m ruff format --check .
echo "==> Unit + integration (coverage gate 85%)"
"$PY" -m pytest -m "unit or integration" --cov --cov-report=term --cov-report=html:reports/coverage
echo "==> Regression pack"; scripts/regression.sh
echo "All checks passed."
