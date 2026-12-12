#!/usr/bin/env bash
# Start the model (Qwen4-35B-A3B on llama.cpp, :8083; mac/start_qwen4.sh, or this Mac's own ~/.jevh/start_model.sh when
# there is one) and light Jev (the Laya bridge :33004 and the adapter :33001) at login, and restart them
# if they stop: three LaunchAgents in ~/Library/LaunchAgents. Run again after moving this folder.
#   mac/install_autostart.sh            # install (or update) and start them now
#   mac/install_autostart.sh --remove   # stop them and remove them
# Logs: ~/Strata-data/logs/launchd-strata.log, openjev/logs/launchd-*.log
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
AGENTS="$HOME/Library/LaunchAgents"
UID_=$(id -u)
LABELS=(ai.jevh.qwen4 ai.jevh.strata ai.jevh.laya ai.jevh.jev-adapter ai.jevh.dashboard ai.jevh.keepawake ai.jevh.watchdog ai.jevh.telegram)

for l in "${LABELS[@]}"; do launchctl bootout "gui/$UID_/$l" 2>/dev/null || true; rm -f "$AGENTS/$l.plist"; done
for _ in $(seq 1 30); do launchctl list | grep -q "ai\.jevh\." || break; sleep 1; done   # (bootout returns before they stop)
[ "${1:-}" = "--remove" ] && { echo "removed: ${LABELS[*]}"; exit 0; }

mkdir -p "$AGENTS" "$HOME/Strata-data/logs" "$REPO/openjev/logs"
boot() { for _ in 1 2 3 4 5 6; do launchctl bootstrap "gui/$UID_" "$1" 2>/dev/null && return 0; sleep 3; done; launchctl bootstrap "gui/$UID_" "$1"; }   # (retries: a stopping agent refuses for a moment)
xml() { python3 -c 'import sys,html; print(html.escape(sys.argv[1]))' "$1"; }

plist() {   # label, working dir, log, env (k=v;k=v), then the command
  local label=$1 cwd=$2 log=$3 env=$4; shift 4
  {
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
    echo '<plist version="1.0"><dict>'
    echo "  <key>Label</key><string>$label</string>"
    echo '  <key>ProgramArguments</key><array>'
    for a in "$@"; do echo "    <string>$(xml "$a")</string>"; done
    echo '  </array>'
    echo "  <key>WorkingDirectory</key><string>$(xml "$cwd")</string>"
    echo '  <key>EnvironmentVariables</key><dict>'
    echo '    <key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>'
    local kv=()
    [ -n "$env" ] && IFS=';' read -ra kv <<< "$env"
    for p in ${kv[@]+"${kv[@]}"}; do [ -n "$p" ] && echo "    <key>${p%%=*}</key><string>$(xml "${p#*=}")</string>"; done
    echo '  </dict>'
    echo '  <key>RunAtLoad</key><true/>'
    echo '  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>'
    echo '  <key>ThrottleInterval</key><integer>30</integer>'
    echo '  <key>ProcessType</key><string>Interactive</string>'
    echo "  <key>StandardOutPath</key><string>$(xml "$log")</string>"
    echo "  <key>StandardErrorPath</key><string>$(xml "$log")</string>"
    echo '</dict></plist>'
  } > "$AGENTS/$label.plist"
  plutil -lint "$AGENTS/$label.plist" >/dev/null
  boot "$AGENTS/$label.plist"
  echo "installed and started: $label"
}

OJ="$REPO/openjev"
# The model. ai.jevh.strata is still in LABELS so this removes it; to go back to Strata, swap these lines for
#   plist ai.jevh.strata "$REPO" "$HOME/Strata-data/logs/launchd-strata.log" "HOME=$HOME" /bin/bash "$HERE/start_strata.sh"
# and the watchdog's check (mac/watchdog.sh), and set the model in ~/.jevh/config.yaml back to qwen3.8-flash-next-coder.
# A start script of this Mac's own, ~/.jevh/start_model.sh (or $JEVH_HOME/start_model.sh), runs instead of
# mac/start_qwen4.sh: another server or model setup that serves the same API on :8083 (so the watchdog and
# ~/.jevh/config.yaml still match) and survives this script being run again. Its log: ~/models/logs/launchd-model.log.
mkdir -p "$HOME/models/logs"
MODEL_START="$HERE/start_qwen4.sh"; MODEL_LOG="$HOME/models/logs/launchd-qwen4.log"
if [ -f "${JEVH_HOME:-$HOME/.jevh}/start_model.sh" ]; then
  MODEL_START="${JEVH_HOME:-$HOME/.jevh}/start_model.sh"; MODEL_LOG="$HOME/models/logs/launchd-model.log"
  echo "model: $MODEL_START (this Mac's own start script)"
fi
plist ai.jevh.qwen4 "$REPO" "$MODEL_LOG" "HOME=$HOME" \
  /bin/bash "$MODEL_START"
plist ai.jevh.laya "$OJ" "$OJ/logs/launchd-laya.log" "LAYA_DEVICE=cpu;LAYA_THREADS=8;LAYA_CHECKPOINT=$OJ/models/laya-harness" \
  "$OJ/.venv/bin/python" laya_bridge.py
plist ai.jevh.jev-adapter "$OJ" "$OJ/logs/launchd-adapter.log" "" \
  "$OJ/.venv/bin/python" systemone.py

# The dashboard (http://127.0.0.1:8740), bound to this Mac only. For the phone: `tailscale serve --bg --https=10000
# http://127.0.0.1:8740`, then run this script again with JEVH_ALLOW_HOST=<this-mac>.<tailnet>.ts.net:10000.
ALLOW=()
[ -n "${JEVH_ALLOW_HOST:-}" ] && ALLOW=(--allow-host "$JEVH_ALLOW_HOST")
plist ai.jevh.dashboard "$REPO" "$HOME/.jevh/workspace/dashboard.log" "HOME=$HOME;PYTHONUNBUFFERED=1" \
  "$REPO/.venv/bin/jevh" dashboard --no-browser --port 8740 ${ALLOW[@]+"${ALLOW[@]}"}

# Keep the Mac from sleeping while it is logged in (the display may still sleep): Apple's caffeinate holds the
# "no idle sleep" assertion for as long as it runs. No system setting is changed; --remove takes it away.
plist ai.jevh.keepawake "$HOME" "/dev/null" "" /usr/bin/caffeinate -i -s

# Telegram (mac/telegram_bridge.py), only once ~/.jevh/telegram.env holds TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHATS.
if [ -f "$HOME/.jevh/telegram.env" ]; then
  plist ai.jevh.telegram "$REPO" "$HOME/.jevh/workspace/telegram.log" "PYTHONUNBUFFERED=1" \
    "$REPO/.venv/bin/python" "$HERE/telegram_bridge.py"
fi

# The watchdog: every 5 minutes, restarts a service that is running but has stopped answering (mac/watchdog.sh).
cat > "$AGENTS/ai.jevh.watchdog.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ai.jevh.watchdog</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$(xml "$HERE/watchdog.sh")</string></array>
  <key>StartInterval</key><integer>300</integer>
  <key>StandardOutPath</key><string>$(xml "$HOME/.jevh/workspace/watchdog.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$HOME/.jevh/workspace/watchdog.log")</string>
</dict></plist>
EOF
plutil -lint "$AGENTS/ai.jevh.watchdog.plist" >/dev/null
boot "$AGENTS/ai.jevh.watchdog.plist"
echo "installed and started: ai.jevh.watchdog"
