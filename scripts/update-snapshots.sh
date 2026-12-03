#!/usr/bin/env bash
# Regenerate the MCP tool contract snapshot after an INTENTIONAL tool change.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -n "${PYTHON:-}" ]; then PY="$PYTHON"
elif [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe   # Git Bash on Windows
else PY=python3; fi
MCPSP_UPDATE_SNAPSHOTS=1 "$PY" -m pytest tests/regression/test_tool_contract.py -q
git --no-pager diff --stat -- tests/regression/snapshots
