#!/usr/bin/env bash
# Reach the dashboard from a phone over Tailscale (tailnet only, never funnel). Run it AFTER Tailscale is installed on this
# Mac and on the phone, and both are signed in to the same Tailscale account.
#   mac/connect_phone.sh      # serve the dashboard on https://<this-mac>.<tailnet>.ts.net:10000 and make a sign-up link
# What it does: `tailscale serve --bg --https=10000 http://127.0.0.1:8740` (it stays across restarts), restarts the dashboard
# agent so it answers to that name, and prints a one-time link (30 minutes) that makes the user's account from the phone.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TS=""
for c in tailscale /Applications/Tailscale.app/Contents/MacOS/Tailscale /usr/local/bin/tailscale /opt/homebrew/bin/tailscale; do
  command -v "$c" >/dev/null 2>&1 && { TS="$c"; break; }
done
[ -n "$TS" ] || { echo "Tailscale isn't installed on this Mac yet: https://tailscale.com/download/mac" >&2; exit 1; }

STATE=$("$TS" status --json | python3 -c 'import json,sys; print(json.load(sys.stdin).get("BackendState",""))')
[ "$STATE" = Running ] || { echo "Tailscale is installed but not connected ($STATE): open it and sign in first" >&2; exit 1; }
NAME=$("$TS" status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
echo "this Mac on the tailnet: $NAME"

# (HTTPS certificates must be on for the tailnet; if they are not, tailscale prints a link to turn them on - open it, then run this again)
"$TS" serve --bg --https=10000 http://127.0.0.1:8740
HUB="https://$NAME:10000"

JEVH_ALLOW_HOST="$NAME:10000" "$HERE/install_autostart.sh"
for _ in $(seq 1 60); do curl -sf -m 2 -o /dev/null http://127.0.0.1:8740/ && break; sleep 2; done

echo
echo "On the phone (with Tailscale on), open this link once to make an account (works once, for 30 minutes):"
"$(dirname "$HERE")/.venv/bin/jevh" users invite --hub "$HUB"
echo
echo "After that, the dashboard is at $HUB  (add it to the home screen; the sign-in lasts 30 days from each use)"
