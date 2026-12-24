#!/usr/bin/env bash
# Run by Akshar himself, so the secret name shows only in his own window.   turn_on.sh | turn_on.sh off
# v2, 21 Dec 2026: shorter name, the same name on a second try, and his "hi" from the phone proves the name was typed right.
F="${PING_ENV:-/etc/tom_ping.env}"; T="tom-ping.timer tom-ping-evening.timer tom-ping-status.timer"
if [ "$1" = off ]; then sudo systemctl disable --now $T; sudo rm -f "$F"; echo "Pings are off."; exit 0; fi
N="$(sudo sed -n 's/^PING_TOPIC=//p' "$F" 2>/dev/null)"
if ! [[ "$N" =~ ^tom(-[a-z2-9]{4}){3}$ ]]; then
  N="tom-$(tr -dc 'a-km-np-z2-9' < /dev/urandom | head -c 12 | sed 's/..../&-/g; s/-$//')"      # no l or o: they look like 1 and 0
  printf 'PING_TOPIC=%s\n' "$N" | sudo sh -c 'umask 077; cat > "$1"' _ "$F"
fi
echo; echo "1. In the ntfy app press +, type this name (all small letters), press Subscribe:"; echo; echo "      $N"; echo
echo "2. Open that name in ntfy and send:  hi"; echo
echo "Keep the name secret: whoever has it can read your pings."; echo
echo "Waiting for your hi (up to 5 minutes)..."
S=$(($(date +%s) - 600)); OK=
for _ in $(seq "${PING_TRIES:-60}"); do
  if printf 'url = "https://ntfy.sh/%s/json?poll=1&since=%s"\n' "$N" "$S" | curl -s -m 15 -K - | grep -qi '"message":"hi *[!.]*"'; then OK=1; break; fi
  sleep "${PING_WAIT:-5}"
done
if [ -z "$OK" ]; then echo; echo "No hi arrived, so the name on the phone is different. Fix it there and run this again: the name stays the same."; exit 1; fi
echo; echo "Got your hi, the name is right. Sending a test ping..."
if [ -n "$PING_DRY" ]; then exit 0; fi
sudo systemd-run --quiet --collect --wait --pipe --uid="$(id -u)" -p EnvironmentFile="$F" /usr/bin/python3 -B "$HOME/tom_pings/ping.py" --test || { echo "The test ping could not be sent. Tell Jen."; exit 1; }
read -r -p "Did your phone ping? (y/n) " A
if [ "$A" != y ] && [ "$A" != Y ]; then echo "Not switched on. Check that ntfy may send notifications, then run this again: the name stays the same."; exit 1; fi
rm -f "$HOME/tom_pings/state.json"
sudo systemctl start tom-ping.service && sudo systemctl enable --quiet --now $T || { echo "Could not switch on. Tell Jen."; exit 1; }      # the first run marks past trades as seen
echo "Pings are ON for both TOMs."
