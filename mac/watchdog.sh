#!/usr/bin/env bash
# Run every 5 minutes by launchd (ai.jevh.watchdog, mac/install_autostart.sh): checks that the model server (Qwen4 on llama.cpp), light Jev and the
# dashboard answer, and restarts one that has not answered on 3 checks in a row (15 minutes: room for the model load).
# A crashed one launchd restarts by itself; this catches one that is running but stuck. Log: ~/.jevh/workspace/watchdog.log
set -uo pipefail
STATE="$HOME/.jevh/workspace/watchdog"
mkdir -p "$STATE"
UID_=$(id -u)
check() {   # label, url
  local label=$1 url=$2 f="$STATE/$1.fails" n
  if curl -sf -m 20 -o /dev/null "$url"; then
    rm -f "$f"
  else
    n=$(( $(cat "$f" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$f"
    echo "$(date '+%F %T') $label: no answer from $url ($n in a row)"
    if [ "$n" -ge 3 ]; then
      echo "$(date '+%F %T') $label: restarting"
      launchctl kickstart -k "gui/$UID_/$label"
      rm -f "$f"
    fi
  fi
}
check ai.jevh.qwen4 http://127.0.0.1:8083/v1/models
check ai.jevh.laya http://127.0.0.1:33004/health
check ai.jevh.jev-adapter http://127.0.0.1:33001/health
check ai.jevh.dashboard http://127.0.0.1:8740/
exit 0
