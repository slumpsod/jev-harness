#!/usr/bin/env bash
# Start Strata's server driving strata-mlx (mac/setup_strata_mlx.sh first): the OpenAI API on http://127.0.0.1:8083/v1,
# the Anthropic one on /v1/messages, Strata's chat page on http://127.0.0.1:8083/. Ctrl-C stops it.
#   mac/start_strata.sh            # in this terminal
#   mac/start_strata.sh --bg       # in the background; log in $STRATA_DATA/logs/server.log
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
DATA="${STRATA_DATA:-$HOME/Strata-data}"
SRC="${STRATA_SRC_DIR:-$(dirname "$REPO")/strata-src}"
NAME="${STRATA_MODEL_NAME:-qwen3.8-flash-next-coder}"
CFG="$DATA/strata-mlx-$NAME.json"
PORT="${STRATA_PORT:-8083}"
[ -f "$CFG" ] || { echo "no $CFG: run mac/setup_strata_mlx.sh first" >&2; exit 1; }
if curl -sf "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
  echo "something is already serving on :$PORT"; curl -s "http://127.0.0.1:$PORT/v1/models"; echo; exit 0
fi
cd "$SRC"
CMD=("$SRC/.venv/bin/python" serve/server.py --engine strata --config "$CFG" --port "$PORT")
if [ "${1:-}" = "--bg" ]; then
  mkdir -p "$DATA/logs"
  nohup "${CMD[@]}" > "$DATA/logs/server.log" 2>&1 &
  echo "server: pid $!, loading the model (log: $DATA/logs/server.log)"
  for _ in $(seq 1 300); do
    curl -sf "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1 && { echo "ready on http://127.0.0.1:$PORT/v1"; exit 0; }
    sleep 2
  done
  echo "not ready after 10 minutes: see $DATA/logs/server.log" >&2; exit 1
fi
exec "${CMD[@]}"
