#!/usr/bin/env bash
# Akshar types TOM's keys here. Nothing shows on screen, nothing is printed or logged.
# They go only into /etc/tom.env on this server (root-only, mode 600). Press Enter alone to keep what is there.
set -euo pipefail
F=/etc/tom.env
sudo touch "$F"; sudo chown root:root "$F"; sudo chmod 600 "$F"
T=$(sudo mktemp /etc/.tom.env.XXXXXX); sudo chmod 600 "$T"
trap 'sudo rm -f "$T"' EXIT
NAMES="GROQ_API_KEY FYERS_CLIENT_ID FYERS_APP_ID FYERS_SECRET_KEY FYERS_REDIRECT_URI FYERS_PIN FYERS_TOTP_SECRET"
sudo grep -vE "^($(echo $NAMES | tr ' ' '|'))=" "$F" | sudo tee "$T" > /dev/null || true
for N in $NAMES; do
    printf '%s (hidden, paste then Enter): ' "$N"; IFS= read -r -s V || V=""; echo
    V="$(printf '%s' "$V" | tr -d '\r\n' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
    if [ -n "$V" ]; then printf '%s=%s\n' "$N" "$V" | sudo tee -a "$T" > /dev/null; echo "   saved (${#V} characters)"
    elif sudo grep -q "^$N=." "$F"; then sudo grep "^$N=" "$F" | sudo tee -a "$T" > /dev/null; echo "   kept the old one"
    else echo "   EMPTY"; fi
    unset V
done
sudo mv "$T" "$F"; trap - EXIT
echo "Done. Only this server's admin can read them."
