#!/usr/bin/env bash
# Run by Akshar himself. Asks for the Gmail address and app password, keeps them in a root-only file, sends a test email,
# and only then switches the alerts on.   turn_on.sh off = switch off and delete the saved password.
set -e
if [ "$1" = off ]; then sudo systemctl --no-reload disable --now tom-trade-alert.timer; sudo rm -f /etc/tom_alert.env; echo "Alerts are off; saved password deleted."; exit 0; fi
read -r -p "Your Gmail address: " G
read -r -s -p "The 16-letter app password (nothing shows while you type): " P; echo
P="${P//[[:space:]]/}"
[[ "$G" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]] || { echo "That doesn't look like an email address. Nothing saved."; exit 1; }
[[ "$P" =~ ^[A-Za-z]{16}$ ]] || { echo "An app password is exactly 16 letters. Nothing saved."; exit 1; }
printf 'ALERT_GMAIL=%s\nALERT_APP_PASSWORD=%s\n' "$G" "$P" | sudo sh -c 'umask 077; cat > /etc/tom_alert.env'
unset P
if sudo systemd-run --quiet --collect --wait --pipe --uid="$(id -u)" -p EnvironmentFile=/etc/tom_alert.env /usr/bin/python3 "$HOME/tom_alerts/trade_alert.py" --test; then
  rm -f "$HOME/tom_alerts/state.json"; sudo systemctl start tom-trade-alert.service     # marks past trades as seen
  sudo systemctl --no-reload enable --now tom-trade-alert.timer; echo "Alerts are ON. Check your inbox for the test email."
else
  sudo rm -f /etc/tom_alert.env; echo "Not switched on. The saved password was deleted; you can try again."; exit 1
fi
