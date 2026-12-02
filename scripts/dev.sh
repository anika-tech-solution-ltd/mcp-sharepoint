#!/usr/bin/env bash
# Run the server locally with the fake SharePoint backend and the test console.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-8080}"
if [ ! -d .venv ]; then python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"; fi
export MCPSP_ENABLE_CONSOLE="${MCPSP_ENABLE_CONSOLE:-true}"
export MCPSP_ALLOWED_ORIGINS="${MCPSP_ALLOWED_ORIGINS:-http://127.0.0.1:$PORT,http://localhost:$PORT}"
echo "Test console: http://127.0.0.1:$PORT/console/"
exec .venv/bin/mcp-sharepoint serve --port "$PORT"
