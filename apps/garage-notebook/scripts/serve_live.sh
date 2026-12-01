#!/usr/bin/env bash
# Run the notebook server with the live model, from this folder.
#   NOTEBOOK_ADMIN_TOKEN=<16+ characters> scripts/serve_live.sh [host] [port]
# The phone reaches it over Tailscale, so pass the Tailscale address as the host (for example 100.67.231.50).
# The token is read from the environment and is never written anywhere by this script.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
: "${NOTEBOOK_ADMIN_TOKEN:?Set NOTEBOOK_ADMIN_TOKEN to at least 16 characters}"
host="${1:-127.0.0.1}"
port="${2:-8000}"
cd "$here"
export NOTEBOOK_LLM=on NOTEBOOK_LLM_TIMEOUT=45 NOTEBOOK_LLM_MAX_TOKENS=8000
export NOTEBOOK_LLM_CACHE_DIR="$here/data/llm-cache"
export NOTEBOOK_DB_PATH="$here/data/notebook.sqlite3"
export PYTHONPATH="$here"
exec "$here/../../.venv/bin/python" app.py serve "$host" "$port"
