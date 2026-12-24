#!/usr/bin/env bash
# Switch TOM's schedules on. To switch them off:  bash deploy/server/enable.sh off
set -euo pipefail
if [ "$(id -un)" = "root" ] && ! command -v sudo > /dev/null; then sudo() { "$@"; }; fi
TIMERS="tom-filter.timer tom-minds.timer tom-session.timer tom-review.timer tom-coach.timer tom-backup.timer"
if [ "${1:-on}" = "off" ]; then
    sudo systemctl disable --now $TIMERS
    sudo systemctl stop tom-session.service
    echo "TOM's schedules are off."
else
    sudo systemctl enable --now $TIMERS
    systemctl list-timers 'tom-*' --no-pager
fi
