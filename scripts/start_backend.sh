#!/bin/bash
# Start the CAPME backend in the background, for the desk and the phone.
#
#   scripts/start_backend.sh            # start, or restart if one is running
#   scripts/start_backend.sh stop       # stop it
#   scripts/start_backend.sh status     # is it running, and the last log lines
#
# No secret values here. The bearer token and the TLS paths come from the secrets file (INSTALL.md, section 2).
# Every setting below can be overridden from the environment, for example:
#   CAPME_RUN_DIR=~/capme-run OLLAMA_HOST=http://gpu-box:11434 scripts/start_backend.sh
#
# CAPME_RUN_DIR is the working folder: the backend keeps data/ (the SQLite databases and Project sources) and reads
# config/ relative to it, and the log goes to $CAPME_RUN_DIR/backend.log. Keep it outside /tmp, which a reboot clears.
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
RUN_DIR=${CAPME_RUN_DIR:-$REPO}
PY=${CAPME_PYTHON:-$REPO/.venv/bin/python}
LOG=$RUN_DIR/backend.log
MEM=${CAPME_MEMORY_MAX:-3G}

running() { pgrep -f "python -m capme.mai[n]" || true; }

stop() {
  local pids
  pids=$(running)
  if [ -n "$pids" ]; then
    kill $pids
    for _ in 1 2 3 4 5 6 7 8; do [ -z "$(running)" ] && break; sleep 1; done
    echo "stopped backend ($pids)"
  fi
}

case "${1:-start}" in
  stop) stop; exit 0 ;;
  status)
    pids=$(running)
    if [ -n "$pids" ]; then echo "running: $pids"; else echo "not running"; fi
    [ -f "$LOG" ] && tail -5 "$LOG"
    exit 0 ;;
  start) ;;
  *) echo "usage: $0 [start|stop|status]" >&2; exit 2 ;;
esac

[ -x "$PY" ] || { echo "no Python at $PY: run the setup in INSTALL.md first" >&2; exit 1; }
STATIC=${CAPME_STATIC_DIR:-$REPO/src/desktop/dist}
[ -f "$STATIC/index.html" ] || echo "note: no desk build at $STATIC (cd src/desktop && npm run build)" >&2

stop
mkdir -p "$RUN_DIR"
cd "$RUN_DIR"

export CAPME_SECRETS_FILE=${CAPME_SECRETS_FILE:-$HOME/.config/capme/secrets.env}
export CAPME_STATIC_DIR=$STATIC
export CAPME_LLM_PROVIDER=${CAPME_LLM_PROVIDER:-anthropic}
[ -n "${CAPME_LLM_MODEL:-}" ] && export CAPME_LLM_MODEL
export CAPME_LLM_MAX_TOKENS=${CAPME_LLM_MAX_TOKENS:-8192}
# The Jev_Classifier (tev1) runs on Ollama. With Ollama on another machine, the classifier needs more time than the
# defaults made for a local one (Req 21.16 allows the override); about 1 s alone, up to 4 s under load was measured.
export OLLAMA_HOST=${OLLAMA_HOST:-http://localhost:11434}
if [ "$OLLAMA_HOST" != "http://localhost:11434" ] && [ "$OLLAMA_HOST" != "http://127.0.0.1:11434" ]; then
  export CAPME_JEV_TIMEOUT_VOICE_INTENT_MS=${CAPME_JEV_TIMEOUT_VOICE_INTENT_MS:-15000}
  export CAPME_JEV_TIMEOUT_MUTATION_RISK_MS=${CAPME_JEV_TIMEOUT_MUTATION_RISK_MS:-15000}
fi
export PYTHONUNBUFFERED=1

# The memory cap keeps a runaway backend from taking the machine down; it does not cover Ollama.
if command -v systemd-run >/dev/null; then
  setsid nohup systemd-run --user --scope -q -p MemoryMax="$MEM" -p MemorySwapMax=0 \
    "$PY" -m capme.main > "$LOG" 2>&1 < /dev/null &
else
  setsid nohup "$PY" -m capme.main > "$LOG" 2>&1 < /dev/null &
fi

sleep 4
if [ -n "$(running)" ]; then
  echo "backend started; log: $LOG"
  grep -m1 -iE "listening|uvicorn running" "$LOG" || true
else
  echo "backend did not start; last log lines:" >&2
  tail -20 "$LOG" >&2
  exit 1
fi
