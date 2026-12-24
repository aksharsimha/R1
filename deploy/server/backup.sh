#!/usr/bin/env bash
# Daily copy of both TOMs' memory (account, journal, settings, Coach notes). Keeps 30 days of each.
# Separate files, so the two TOMs stay apart. Live TOM goes first: a fault in Intraday's copy can't stop his.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="$HOME/tom_backups"
mkdir -p "$DEST"

copy_one() {   # $1 = folder holding tom_data, $2 = file name start
  local out="$DEST/$2_$(date +%F).tar.gz"
  [ -d "$1/tom_data" ] || { echo "$2: no tom_data yet"; return 0; }
  tar -czf "$out.part" -C "$1" tom_data && gzip -t "$out.part" && mv "$out.part" "$out" || { rm -f "$out.part"; return 1; }
  ls -1t "$DEST/$2"_*.tar.gz | tail -n +31 | xargs -r rm --
  echo "$2: backed up to $DEST"
}

rc=0
copy_one "$APP_DIR" tom_data || { echo "FAILED: live TOM backup"; rc=1; }
copy_one "$HOME/tom_intraday" intraday_data || { echo "FAILED: Intraday TOM backup"; rc=1; }
exit $rc
