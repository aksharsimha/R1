#!/usr/bin/env bash
# TOM cockpit, display only.   Usage: ~/tom/cockpit.sh [refresh seconds, default 60]   Ctrl-C to stop.
# Deliberately WITHOUT FYERS (Akshar, 15 Dec 2026): FYERS allows 5,000 requests a day and they all belong to TOM.
# Prices here come from the public feeds (nse_live / yfinance) and can differ slightly from the ones TOM trades on.
T="$HOME/tom"; cd "$T" || exit 1
exec env -u FYERS_APP_ID "$T/.venv/bin/python" -W ignore "$T/cockpit.py" "${1:-60}"
