#!/usr/bin/env bash
# Run a command once as a LaunchAgent and show its output as it goes. macOS grants Accessibility and Screen Recording to
# the app a program was started from (Terminal, an IDE, Claude...); started by launchd, the program is its own: the
# permission given to this checkout's Python (System Settings > Privacy & Security > Accessibility) is the one that counts,
# the same as for the dashboard (mac/install_autostart.sh). So a desktop-tool bench runs the way the dashboard runs.
#   mac/run_as_agent.sh .venv/bin/python evals/bench/desktop_mac.py --reps 3
set -euo pipefail
[ $# -gt 0 ] || { echo "usage: mac/run_as_agent.sh <command> [args...]" >&2; exit 2; }
REPO="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="ai.jevh.oneoff.$$"
LOG="$HOME/.jevh/workspace/oneoff-$$.log"
PLIST="$(mktemp -d)/$LABEL.plist"
mkdir -p "$(dirname "$LOG")"
: > "$LOG"
xml() { python3 -c 'import sys,html; print(html.escape(sys.argv[1]))' "$1"; }
{
  echo '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
  echo "<plist version=\"1.0\"><dict><key>Label</key><string>$LABEL</string><key>ProgramArguments</key><array>"
  for a in "$@"; do echo "<string>$(xml "$a")</string>"; done
  echo "</array><key>WorkingDirectory</key><string>$(xml "$REPO")</string>"
  echo "<key>EnvironmentVariables</key><dict><key>PYTHONUNBUFFERED</key><string>1</string><key>HOME</key><string>$(xml "$HOME")</string>"
  echo "<key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>"
  echo "<key>RunAtLoad</key><true/><key>KeepAlive</key><false/>"
  echo "<key>StandardOutPath</key><string>$(xml "$LOG")</string><key>StandardErrorPath</key><string>$(xml "$LOG")</string>"
  echo "</dict></plist>"
} > "$PLIST"
plutil -lint "$PLIST" >/dev/null
trap 'launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true; rm -f "$PLIST"' EXIT
launchctl bootstrap "gui/$(id -u)" "$PLIST"
tail -n +1 -f "$LOG" &
TAIL=$!
sleep 2
while launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | grep -q 'state = running'; do sleep 2; done
sleep 1
kill $TAIL 2>/dev/null || true
echo "(exit: $(launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | awk '/last exit code/ {print $NF}'); log: $LOG)"
