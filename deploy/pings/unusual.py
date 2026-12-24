"""Unusual moves of every TOM, one short phone ping each (Akshar, 23 Dec 2026: "ping me actions which are unusual ... not only
BV1's but everyone's"). Read-only: reads the TOMs' files, changes nothing. Market hours only (09:15-15:30 IST, weekdays).
Ordinary trades are NOT repeated here: ping.py already pings every Live and Intraday trade.

What counts as unusual:
  BV1        changed TOM's call; pushed 5+ points; sat silent because NIFTY could not be read
  TV1        any sale by a stop or trailing stop (his trades are not pinged otherwise); buys summed in one ping a look
  any TOM    worth 1.5%+ less than yesterday's close, before tax (once a day each, Live and TV1)
  Intraday   hit his daily loss limit (no more buys today)
Called by ping.py every minute; `python3 unusual.py --preview` prints what today would have sent, sends nothing.
"""
import json
import os
import sys
from datetime import datetime, time, timedelta, timezone

HOME = os.path.expanduser("~")
IST = timezone(timedelta(hours=5, minutes=30))
LIVE, TV1, INTRA = (os.path.join(HOME, d, "tom_data") for d in ("tom", "tom_tv1", "tom_intraday"))
STATE = os.path.join(HOME, "tom_pings", "unusual_state.json")
BIG_PUSH = 0.05          # 5 points of TOM's confidence
DAY_DROP = 1.5           # % down on the day
FLIPS = {"BV1 holds": "turned a BUY into a HOLD", "BV1 keeps it": "kept a stock TOM wanted to sell",
         "BV1 lifts it": "turned a refused BUY into a BUY"}


def tail(path, max_bytes=4_000_000):
    """The last lines of a growing .jsonl file, parsed; bad lines skipped."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.seek(max(0, fh.tell() - max_bytes))
            raw = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out = []
    for ln in raw[1:] if size else raw:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def market_hours(now):
    return now.weekday() < 5 and time(9, 15) <= now.time() <= time(15, 30)


def _safe(rows, fn):
    """Run fn on each row; a malformed row is skipped, never stops the rest (final review, 23 Dec)."""
    for r in rows:
        try:
            fn(r)
        except Exception:
            continue


def events(now):
    """Every unusual thing today: [(key, title, text)]. Keys make each one ping only once."""
    day = now.date().isoformat()
    ev = []

    def bv1_row(m):
        if not str(m.get("at", "")).startswith(day):
            return
        if m.get("down") is None and m.get("chance") is None:
            ev.append((f"bv1silent|{day}", "BV1 is sitting out",
                       "NIFTY couldn't be read, so BV1 isn't steering TOM for now. TOM decides alone. Paper money."))
            return
        shift = 0.5 * 2 * (float(m["chance"]) - 0.5)
        if abs(shift) >= BIG_PUSH:
            ev.append((f"bv1push|{day}|{m['symbol']}", f"BV1 pushed hard on {m['symbol']}",
                       f"{m['at'][11:16]}: BV1 moved TOM's confidence {shift*100:+.0f} points (usually about 2). "
                       f"TOM's own call was {m.get('tom_action')}. Paper money."))
    _safe(tail(os.path.join(LIVE, "bv1_meetings.jsonl"), 1_500_000), bv1_row)

    def flip_row(d):
        if not str(d.get("decided_at", "")).startswith(day):
            return
        reason = (d.get("decision") or {}).get("reason", "")
        for tag, what in FLIPS.items():
            if tag in reason:
                ev.append((f"bv1flip|{day}|{d.get('symbol')}|{tag}", f"BV1 changed a call: {d.get('symbol')}",
                           f"{d['decided_at'][11:16]}: BV1 {what} on {d.get('symbol')}. Paper money."))
    _safe(tail(os.path.join(LIVE, "journal.jsonl")), flip_row)

    # TV1: stop sales (fixed and trailing), and buys summed per look
    buys = {}

    def tv1_row(d):
        if not str(d.get("decided_at", "")).startswith(day) or not d.get("execution"):
            return
        dec, ex = d.get("decision") or {}, d["execution"]
        at = d["decided_at"][11:16]
        if dec.get("action") == "SELL" and dec.get("path") in ("STOP_LOSS", "TRAILING_STOP"):
            kind = "trailing stop" if dec.get("path") == "TRAILING_STOP" else "stop"
            ev.append((f"tv1stop|{day}|{d.get('symbol')}|{at}", f"TV1 {kind}: sold {d.get('symbol')}",
                       f"{at}: TV1's {kind} sold {float(ex.get('quantity') or 0):g} {d.get('symbol')} at Rs "
                       f"{float(ex.get('price') or 0):,.2f}. Paper money."))
        elif dec.get("action") == "BUY":
            buys.setdefault(at, []).append(str(d.get("symbol")))
    _safe(tail(os.path.join(TV1, "journal.jsonl")), tv1_row)
    for at, syms in buys.items():
        ev.append((f"tv1buy|{day}|{at}", f"TV1 bought {len(syms)}", f"{at}: TV1 bought {', '.join(syms)}. Paper money."))
    # big drop on the day, Live and TV1
    for name, folder in (("Live TOM", LIVE), ("TV1", TV1)):
      try:
        eq = tail(os.path.join(folder, "equity.jsonl"), 300_000)
        before = [e for e in eq if str(e.get("at", "")) < day]
        now_v = [e for e in eq if str(e.get("at", "")).startswith(day)]
        if before and now_v and before[-1].get("value"):
            pct = (now_v[-1]["value"] / before[-1]["value"] - 1) * 100
            if pct <= -DAY_DROP:
                ev.append((f"drop|{day}|{name}", f"{name} down {pct:.1f}% since yesterday",
                           f"{now_v[-1]['at'][11:16]}: {name} is worth Rs {now_v[-1]['value']:,.0f}, {pct:.1f}% below "
                           f"yesterday's close (BEFORE tax; a loss has no tax). Paper money."))
      except Exception:
        continue
    # Intraday daily loss limit
    for d in tail(os.path.join(INTRA, "journal.jsonl"), 1_500_000):
        if not isinstance(d, dict):
            continue
        if str(d.get("decided_at", "")).startswith(day) and "daily loss" in str((d.get("guard") or {}).get("reason", "")).lower():
            ev.append((f"intralimit|{day}", "Intraday hit his loss limit",
                       f"{d['decided_at'][11:16]}: Intraday is down 2% today, so he makes no more buys today. Paper money."))
            break
    seen, out = set(), []
    for e in ev:                                   # one ping per key
        if e[0] not in seen:
            seen.add(e[0]); out.append(e)
    return out


def check(sender, now=None, state_path=STATE):
    """Ping what is new; first run of a day marks nothing in advance. Saved after each ping, so a failure retries next minute."""
    now = now or datetime.now(IST)
    if not market_hours(now):
        return ""
    try:
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    day = now.date().isoformat()
    sent = [k for k in state.get("sent", []) if k.split("|")[1:2] == [day]]     # keep only today's keys
    said = []
    for key, title, text in events(now):
        if key in sent:
            continue
        try:
            sender(title, text)
        except OSError as e:
            said.append(f"unusual ping failed ({type(e).__name__})")
            break
        sent.append(key)
        with open(state_path + ".new", "w", encoding="utf-8") as fh:
            json.dump({"sent": sent}, fh)
        os.replace(state_path + ".new", state_path)
        said.append(title)
    return "; ".join(said)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--preview"]:
        when = datetime.now(IST)
        if len(sys.argv) > 2:
            when = datetime.fromisoformat(sys.argv[2]).replace(tzinfo=IST)
        for _k, t, x in events(when):
            print(f"[{t}]\n{x}\n")
