#!/usr/bin/env bash
# Read-only smoke test against a deployed server (run after every deploy).
# Usage: scripts/smoke-test.sh https://mcp-sharepoint-xxxx.run.app [token-file] [site-url]
# Pass site-url when the read app has Sites.Selected only (site search is then refused).
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -n "${PYTHON:-}" ]; then PY="$PYTHON"
elif [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe   # Git Bash on Windows
else PY=python3; fi
export MCPSP_LIVE_URL="${1:?usage: smoke-test.sh <url> [token-file] [site]}"
TOKEN_FILE="${2:-token.txt}"
if [ -f "$TOKEN_FILE" ]; then export MCPSP_LIVE_TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
else echo "WARN: no token file '$TOKEN_FILE' - only unauthenticated checks will run" >&2; fi
if [ -n "${3:-}" ]; then export MCPSP_LIVE_SITE="$3"; fi
"$PY" -m pytest -m live tests/live -v -s
