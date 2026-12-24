#!/usr/bin/env bash
# Sets up TOM on a fresh Ubuntu 24.04 server from any provider (x86 or Arm).
# Safe to run again after an update.
# Run from the unpacked folder:  bash deploy/server/setup.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
RUN_USER="$(id -un)"
ENV_FILE=/etc/tom.env

if [ -n "${SUDO_USER:-}" ]; then
    echo "Run this without sudo; it asks for sudo itself where needed." >&2
    exit 1
fi
# Some providers log you in as root; then sudo isn't needed (or installed).
if [ "$RUN_USER" = "root" ] && ! command -v sudo > /dev/null; then
    sudo() { "$@"; }
fi

MEMORY_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
if [ "$MEMORY_MB" -lt 3500 ]; then
    echo "This server has ${MEMORY_MB} MB of memory. TOM needs 4 GB or more." >&2
    exit 1
fi

echo "== 1/5 system packages and India time"
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip unzip
sudo timedatectl set-timezone Asia/Kolkata

echo "== 2/5 Python environment (a few minutes)"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ needed: use Ubuntu 24.04")'
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/deploy/server/requirements-server.txt"
# fyers-apiv3 pins setuptools==68 and torch wants >=77: they can't both be satisfied, so pip
# prints ONE harmless version warning either way. Both libraries run fine on the newer one
# (verified: live FYERS quote + preflight all-pass), so favour torch's floor. Warning is cosmetic.
"$APP_DIR/.venv/bin/pip" install --upgrade "setuptools>=77.0.3"

echo "== 3/5 Groq key (typed here, stored only on this server)"
if sudo test -f "$ENV_FILE"; then
    echo "$ENV_FILE already exists; keeping it."
else
    read -r -s -p "Paste your GROQ_API_KEY and press Enter (Enter alone to skip): " KEY
    echo
    printf 'GROQ_API_KEY=%s\n' "$KEY" | sudo tee "$ENV_FILE" > /dev/null
    sudo chmod 600 "$ENV_FILE"
    unset KEY
fi

echo "== 4/5 schedules"
for unit in "$APP_DIR"/deploy/server/systemd/*; do
    name="$(basename "$unit")"
    sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@USER@|$RUN_USER|g" "$unit" | sudo tee "/etc/systemd/system/$name" > /dev/null
done
sudo systemctl daemon-reload

echo "== 5/5 done"
cat <<MSG
Next, check the server before switching the schedules on:
    cd $APP_DIR && export \$(sudo cat /etc/tom.env) && .venv/bin/python deploy/server/preflight.py
If everything says OK, switch TOM on:
    bash $APP_DIR/deploy/server/enable.sh
MSG
