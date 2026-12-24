#!/usr/bin/env bash
# Intraday TOM's day (cron, 09:25 Mon-Fri). Also: run.sh cockpit [sec] | run.sh check
# The cockpit runs without FYERS settings, so watching it never uses the request limit both TOMs share.
# Sandbox: cannot open TOM's records, the shadow race or the backups; TOM's folder is read-only to him (he borrows the
# Python install and today's FYERS pass); capped memory, lowest priority, first to be stopped if memory runs out.
I="$HOME/tom_intraday"; T="$HOME/tom"
BOX=(--collect --quiet --uid="$(id -u)" --gid="$(id -g)" -E HOME="$HOME" -E TERM="${TERM:-xterm-256color}"
  -p EnvironmentFile=/etc/tom.env -p UnsetEnvironment=GROQ_API_KEY -p WorkingDirectory="$I"
  -p InaccessiblePaths="$T/tom_data $HOME/tom_shadow $HOME/tom_backups" -p ReadOnlyPaths="$T"
  -p MemoryMax=2600M -p CPUWeight=20 -p Nice=10 -p OOMScoreAdjust=1000)
PY="$T/.venv/bin/python"
case "${1:-day}" in
  day)     exec sudo systemd-run "${BOX[@]}" --unit=tom-intraday -p RuntimeMaxSec=8h "$PY" -W ignore -m tom.intraday ;;
  cockpit) M=--pipe; [ -t 0 ] && [ -t 1 ] && M=--pty; exec sudo systemd-run "${BOX[@]}" --wait $M -p UnsetEnvironment=FYERS_APP_ID "$PY" -W ignore "$I/cockpit.py" "${2:-60}" ;;
  check)   exec sudo systemd-run "${BOX[@]}" --wait --pipe "$PY" -W ignore "$I/check.py" ;;
esac
