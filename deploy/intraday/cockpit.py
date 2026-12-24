"""TOM's cockpit: one screen, no scrolling. The same file serves both TOMs: the folder it sits in decides whose screen it is, and it
only ever reads that folder. Display only: it never trades, and it never uses FYERS. (The price code it borrows keeps its usual price_cache.json.)
It keeps one small file of its own, cockpit_seen.json, to know when you last looked.
Keys: h home, w watchlist, t trades, m thinking, p positions (then a number for one stock), s past sales, f week report, q quit.   Usage: cockpit.py [refresh seconds, default 60]"""
import json
import os
import re
import shutil
import sys
import textwrap
import threading
import time
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
G, R, Y, B, D, X = "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[2m", "\033[0m"
ANSI = re.compile(r"\033\[[0-9;?]*[A-Za-z]")
WHO = {"live": {"title": "LIVE TOM", "colour": "\033[36m", "every": 15, "offset": 0, "first": (9, 15), "last": (15, 15)},
       "intraday": {"title": "INTRADAY TOM", "colour": "\033[35m", "every": 5, "offset": 3, "first": (9, 28), "last": (15, 28)}}


# ---------- small helpers ----------
def seen(s):
    """How many columns a string takes on screen."""
    return len(ANSI.sub("", s))


def clean(s, n):
    """One safe line of at most n characters (news text can hold anything, including control codes)."""
    s = re.sub(r"\s+", " ", ANSI.sub("", str(s or "")).replace("₹", "Rs ")).strip()
    s = "".join(c if c.isprintable() and ord(c) < 0x2500 else "?" for c in s)
    return s if len(s) <= n else s[:max(0, n - 1)].rstrip() + "…"


def rs(v, sign=False):
    """Rs 1,00,647, with Indian commas."""
    n = abs(int(round(v)))
    s = str(n)
    if n > 999:
        head, tail = s[:-3], s[-3:]
        s = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," + tail
    mark = "-" if round(v) < 0 else "+" if sign else ""
    return f"{mark}Rs {s}"


def tint(v, text):
    return f"{G if v > 0 else R if v < 0 else D}{text}{X}"


def load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def tail_lines(path, max_bytes):
    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, 2)
            fh.seek(max(0, size - max_bytes))
            lines = fh.read().decode("utf-8", "replace").splitlines()
            return lines[1:] if size > max_bytes else lines
    except OSError:
        return []


def day_name(iso):
    return date.fromisoformat(iso).strftime("%a %d %b")


# ---------- reading ----------
def nifty_days(path, memory):
    """{day: NIFTY's move that day in %}, from the last look of each day. Reads only what was added since the last time."""
    box = memory.setdefault("nifty", {"pos": 0, "days": {}})
    try:
        with open(path, "rb") as fh:
            if fh.seek(0, 2) < box["pos"]:                          # a new, shorter file: start again
                box.update(pos=0, days={})
            fh.seek(box["pos"])
            for ln in fh:
                if not ln.endswith(b"\n"):                          # half written: next time
                    break
                box["pos"] += len(ln)
                day, move = re.search(rb'"decided_at": "(\d{4}-\d\d-\d\d)', ln), re.search(rb'"market_change_pct": (-?[\d.]+)', ln)
                if day and move:
                    box["days"][day[1].decode()] = float(move[1])
    except OSError:
        pass
    return dict(box["days"])


def read_files(data, root, journal_bytes=600_000, memory=None):
    """Everything on disk the screen needs, for one TOM."""
    entries = []
    for ln in tail_lines(os.path.join(data, "journal.jsonl"), journal_bytes):
        try:
            e = json.loads(ln)
            if isinstance(e, dict) and e.get("decided_at"):
                entries.append(e)
        except ValueError:
            pass
    equity = []
    for ln in tail_lines(os.path.join(data, "equity.jsonl"), 400_000):
        try:
            e = json.loads(ln)
            equity.append({"at": str(e["at"]), "value": float(e["value"]), "nifty": float(e.get("benchmark") or 0)})
        except (ValueError, KeyError, TypeError):
            pass
    return {"account": load_json(os.path.join(data, "users", "tom", "virtual_trading.json")), "state": load_json(os.path.join(data, "state.json")),
            "equity": equity, "log": tail_lines(os.path.join(data, "runner.log"), 120_000), "journal": entries,
            "nifty_days": {} if memory is None else nifty_days(os.path.join(data, "journal.jsonl"), memory),
            "saved_prices": load_json(os.path.join(root, "price_cache.json"))}


def price_for(sym, quote, files, memory):
    """(price, how good: live, late or old). A missing price never makes a stock vanish: the last price known is used and marked old."""
    try:
        got = quote(sym)
        if got and float(got["price"]) > 0:
            memory[sym] = float(got["price"])
            return memory[sym], "late" if got.get("source") == "yfinance" else "live"      # Yahoo can run up to 20 minutes behind
    except Exception:
        pass
    if sym in memory:
        return memory[sym], "old"
    saved = files["saved_prices"].get(sym)
    if isinstance(saved, dict) and saved.get("price"):
        return float(saved["price"]), "old"
    for e in reversed(files["journal"]):
        if e.get("symbol") == sym and e.get("price"):
            return float(e["price"]), "old"
    return float(files["account"]["holdings"][sym]["average_cost"]) if sym in files["account"].get("holdings", {}) else None, "old"


def exit_levels(who, h, meta, rules):
    """The prices at which TOM sells: (lower, upper, is the lower one a trailing stop?). None when he never sells it on price."""
    avg = float(h["average_cost"])
    low = max(avg, float(meta.get("price") or 0)) * (1 - rules["stop"] / 100)
    if who == "intraday":
        return low, avg * (1 + rules["target"] / 100), False
    peak = float(h.get("peak_price") or 0)
    if peak >= avg * (1 + rules["trail_from"] / 100):
        trail = peak * (1 - rules["trail"] / 100)
        if trail >= rules["break_even"](float(h["quantity"]), avg):  # the guard never sells a trailing winner below break-even
            return trail, peak, True
    return low, avg * (1 + rules["trail_from"] / 100), False


def build(who, files, quote, sums, rules, now, is_open, memory, since=None):
    """Turn the files into the facts the screen shows."""
    acct, state, today = files["account"], files["state"], now.date().isoformat()
    if "cash" not in acct:
        raise ValueError("his account file could not be read")
    cash, start = float(acct["cash"]), float(acct.get("starting_capital", 100000.0))
    meta = state.get("holdings_meta") or {}
    rows, prices, total = [], {}, cash
    for sym, h in acct.get("holdings", {}).items():
        qty, avg = float(h.get("quantity", 0)), float(h.get("average_cost", 0))
        if qty <= 0:
            continue
        price, how = price_for(sym, quote, files, memory)
        prices[sym] = price
        total += qty * price
        fund = sym in rules["funds"]
        rows.append({"sym": sym, "qty": qty, "price": price, "how": how, "old": how == "old", "gain": qty * (price - avg), "pct": (price / avg - 1) * 100 if avg else 0.0,
                     "avg": avg, "levels": None if fund else exit_levels(who, h, meta.get(sym) or {}, rules), "why": (meta.get(sym) or {}).get("reason_check")})
    rows.sort(key=lambda r: (r["levels"] is None, -r["pct"]))
    trades = [t for t in acct.get("transactions", []) if t.get("type") in ("BUY", "SELL")]
    day = state.get("day_start") or {}
    snap = {"who": who, "now": now, "open": is_open, "cash": cash, "start": start, "total": total, "rows": rows, "trades": trades, "day": day.get("date"),
            "is_today": day.get("date") == today, "rules": rules, "state": state, "journal": files["journal"], "watch": state.get("watchlist") or {},
            "bought": len({t["symbol"] for t in trades if t["type"] == "BUY" and t["timestamp"][:10] == today})}
    snap.update(sums(acct, prices, rows, today, day.get("date") or today, quote, files, memory))
    if who == "live" and day.get("value"):
        # his day starts at the evening before, so what happened overnight counts; his own day_start is only taken at about 09:15
        end = total if snap["is_today"] else next((e["value"] for e in reversed(files["equity"]) if e["at"][:10] == day["date"]), None)
        before = next((e["value"] for e in reversed(files["equity"]) if e["at"][:10] < day["date"]), None)
        snap["day_gain"] = None if end is None or before is None else end - before
    snap["loss_stop"] = bool(snap["is_today"] and day.get("value") and (total / float(day["value"]) - 1) * 100 <= -rules["day_loss"])
    snap["scores"] = {}
    for ln in files["log"]:
        if "filter run at" in ln:
            snap["scores"] = {}
        m = re.search(r"\s([A-Z0-9&.\-]+): ([\d.]+) pts \((.*)\)", ln)
        if m:
            snap["scores"][m[1]] = (float(m[2]), m[3])
    snap["log"] = [ln for ln in files["log"] if ln.startswith(today)]
    snap["health"] = health(who, snap, now)
    snap["since"], snap["history"] = since, history(files["equity"], trades)
    if who == "intraday":                                           # a day he looked but didn't trade counts as zero
        snap["nifty_days"], did = files.get("nifty_days") or {}, dict(snap.get("days") or [])
        snap["days"] = [(d, did.get(d, 0.0)) for d in sorted(set(did) | set(snap["nifty_days"]))]
    snap["costs"] = sum(float(t.get("costs") or 0) for t in trades)
    snap["sales"] = past_sales(who, snap, quote, files, memory)
    return snap


def last_trading_day(now, holiday):
    """The last day TOM should have finished by now: today after the close, else the trading day before."""
    d = now.date() if (now.hour, now.minute) >= (15, 35) else now.date() - timedelta(days=1)
    while d.weekday() >= 5 or holiday(d):
        d -= timedelta(days=1)
    return d


def health(who, snap, now):
    """[(level, text)]: ok, warn, bad or idle. Red means something is really stuck. Worked out again at every redraw."""
    cfg, out, today, log = WHO[who], [], now.date().isoformat(), snap["log"]
    last = str(snap["state"].get("last_cycle_at") or "")
    began = now.replace(hour=cfg["first"][0], minute=cfg["first"][1], second=0, microsecond=0)
    if not last:
        out.append(("warn", "No look recorded yet"))
    else:
        at = datetime.fromisoformat(last)
        late = snap["open"] and (now - max(at, began)).total_seconds() > (2 * cfg["every"] + 5) * 60
        missed = not snap["open"] and at.date() < last_trading_day(now, snap["rules"]["holiday"])
        text = f"Last look {max(0, int((now - at).total_seconds() // 60))} min ago" if last[:10] == today and snap["open"] else f"Last look {day_name(last[:10])} {last[11:16]}"
        out.append(("bad" if late else "warn" if missed else "ok" if snap["open"] else "idle", text + (", STUCK?" if late else f", missed {last_trading_day(now, snap['rules']['holiday']):%a %d %b}" if missed else "")))
        if snap["open"] and last[:10] == today and not snap["is_today"]:
            out.append(("warn", "A holding has no price, so his day hasn't opened"))
    n = len(snap["rows"])
    if n:
        old, late = (sum(r["how"] == k for r in snap["rows"]) for k in ("old", "late"))
        notes = [f"{old} old"] * bool(old) + [f"{late} up to 20 min late"] * bool(late and snap["open"])
        out.append(("warn" if notes else "ok" if snap["open"] else "idle", f"Screen prices {n - old} of {n}" + (f" ({', '.join(notes)})" if notes else "")))
    if who == "intraday" and n and not snap["open"]:
        out.append(("warn", "Still holding after the close"))
    if snap["open"]:
        feed = next((ln for ln in reversed(log) if re.search(r"FYERS prices: \d+|Websocket connected|Connection to remote host was lost|request limit is used up", ln)), None)
        m = re.search(r"FYERS prices: (\d+)(?: fresh)? of (\d+)", feed or "")
        if m:
            out.append(("ok" if m[1] == m[2] else "bad" if m[1] == "0" else "warn", f"TOM's prices {m[1]} of {m[2]} at {feed[11:16]}"))
        elif feed and "connected" in feed:
            out.append(("ok", f"FYERS stream connected at {feed[11:16]}"))
        elif feed and "lost" in feed:
            out.append(("warn", f"FYERS stream dropped at {feed[11:16]}"))
    if snap["loss_stop"]:
        out.append(("warn", f"No new buys: down {snap['rules']['day_loss']:g}% today"))
    wrong = next((ln for ln in reversed(log) if "ERROR" in ln), None)
    if wrong:
        out.append(("warn", f"{wrong[11:16]} " + clean(re.sub(r"^.*?ERROR:?\s*", "", wrong), 70)))
    return out


def next_look(who, now, is_open):
    cfg = WHO[who]
    if not is_open:
        return ""
    t = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    while (t.minute - cfg["offset"]) % cfg["every"] or (t.hour, t.minute) < cfg["first"]:
        t += timedelta(minutes=1)
    return f"next look {t:%H:%M}" if (t.hour, t.minute) <= cfg["last"] else "no more looks today"


# ---------- the story: fixed rules, no AI, so it can't make things up ----------
PLAIN = [(re.compile(a), b) for a, b in (
    (r"doesn't hold this stock", "He doesn't own it, so there is nothing to sell"),
    (r"under the cash limit", "Not enough free cash"),
    (r"under the position limit|^My own limit for", "He already owns as much of it as he's allowed"),
    (r"under the satellite limit", "His money for single stocks is all used"),
    (r"daily loss limit", "Down 2% today, so no new buys"),
    (r"R-4 cost check", "The buy would be too small to cover its own costs"),
    (r"^Top-up needs|^First read of this holding", "He owns it; needs something new before buying more"),
    (r"S-5 entry bar", "Likes it, but isn't sure enough to buy"),
    (r"R-6 stop check", "Swings too much for his stop"),
    (r"only watching until ([\d:]+)", r"Too early: he only watches until \1"),
    (r"no new buys after ([\d:]+)", r"Too late in the day: no buys after \1"),
    (r"already traded this stock today", "He already traded it today"),
    (r"Intraday: (\d+) buys today", r"He has made all \1 buys for today"),
    (r"square-off", "The day is ending, so he sold it"),
    (r"^Intraday target: up ([\d.]+%)", r"Hit his target: up \1"),
    (r"left over from an earlier day", "Left over from an earlier day, so he sold it"),
    (r"^Stop-loss", "Fell to his stop, so he sold it"),
    (r"^Trailing stop", "Fell back from its high, so he sold to keep the gain"),
    (r"^Close call already held", "A close call earlier, and nothing new since"),
    (r"^Close call and", "A close call he couldn't debate, so he doesn't buy"),
    (r"^Entry deferred.*below today's open", "Likes it, but it is falling today, so he's waiting"),
    (r"^Entry deferred.*off today's high", "Likes it, but it is off today's high, so he's waiting"),
    (r"^Debate judge: HOLD", "Debated it and chose to wait"),
    (r"^Debate judge: (BUY|SELL)", lambda m: f"Debated it and chose to {m[1].lower()}"),
    (r"^Both lenses say hold", "Nothing to do"),
    (r"^Both lenses say BUY, but", "Likes it, but isn't sure enough"),
    (r"^Both lenses say SELL, but", "Doesn't like it, but isn't sure enough to sell"),
    (r"^Both lenses say (BUY|SELL)", lambda m: f"Everything he checks says {m[1].lower()}"),
    (r"^Lenses disagree.*sides with (BUY|SELL)", lambda m: f"Mixed signals, but {m[1].lower()} is stronger"),
    (r"^Lenses disagree", "Mixed signals, so he's waiting"),
    (r"^Only the \w+ lens has a view \((BUY|SELL)\).*too weak", lambda m: f"Only one weak sign to {m[1].lower()}, so he's waiting"),
    (r"^Only the \w+ lens has a view \((BUY|SELL)\)", lambda m: f"One strong sign to {m[1].lower()}"))]


def plain(reason):
    """TOM's reason in everyday words; his own words when there is no safe translation."""
    for pattern, words in PLAIN:
        m = pattern.search(str(reason or ""))
        if m:
            return words(m) if callable(words) else m.expand(words)
    return str(reason or "")


def weekday(iso):
    return date.fromisoformat(iso[:10]).weekday() < 5


def history(equity, trades):
    """The last record of each trading day: [(day, value, the Nifty fund's price)]."""
    days = {e["at"][:10]: (e["value"], e["nifty"]) for e in equity if weekday(e["at"])}
    return [(d, *days[d]) for d in sorted(days)]


def past_sales(who, s, quote, files, memory):
    """What each sold stock did next. Live: against the price now. Intraday: against the last price he saw that same day."""
    out, today = [], s["now"].date()
    for t in [t for t in reversed(s["trades"]) if t["type"] == "SELL"][:25]:
        day, sym, sold = t["timestamp"][:10], t["symbol"], float(t["price"])
        row = {"day": day, "sym": sym, "qty": t["quantity"], "sold": sold, "later": None, "move": None}
        if who == "intraday":
            if t["timestamp"][11:16] >= "15:10":
                row["verdict"] = ("", "sold at day's end, as planned")
            else:
                row["later"] = next((float(e["price"]) for e in reversed(s["journal"]) if e.get("symbol") == sym and e["decided_at"][:10] == day and e.get("price")
                                     and e["decided_at"] > t["timestamp"]), None)
        elif sym in s["rules"]["funds"]:
            continue                                                # moving money between funds isn't a stock call
        else:
            passed = sum((date.fromisoformat(day) + timedelta(days=i)).weekday() < 5 for i in range(1, (today - date.fromisoformat(day)).days + 1))
            if passed < 3:
                row["verdict"] = ("", "too soon to tell")
            box, key = memory.setdefault("sold", {}), sym
            if key not in box or time.time() - box[key][0] > 1800:  # looked up at most twice an hour
                price, how = price_for(sym, quote, files, {})
                box[key] = (time.time(), None if how == "old" else price)      # an old price would fake a verdict
            row["later"] = box[key][1]
        if row["later"]:
            row["move"] = (row["later"] / sold - 1) * 100
        if "verdict" not in row:
            m = row["move"]
            row["verdict"] = ("", "no fresh price to compare") if m is None else (R, "too early") if m >= 2 else (G, "good sale") if m <= -2 else (D, "about even")
        out.append(row)
    return out


def the_day(s):
    """Today in one or two plain sentences."""
    if any(lv == "bad" for lv, _ in s["health"]):
        return "Something is stuck. Don't trust these numbers until HEALTH at the bottom is clear."
    if s.get("day_gain") is None or not s["day"]:
        return "I can't work out today's result yet."
    gain, pct = s["day_gain"], s["day_gain"] / s["start"] * 100
    size = "up " + rs(gain) if round(gain) > 0 else "down " + rs(-gain) if round(gain) < 0 else "exactly level"
    mine = [t["type"] for t in s["trades"] if t["timestamp"][:10] == s["day"]]
    b, n = mine.count("BUY"), mine.count("SELL")
    did = f"bought {b} and sold {n}" if b and n else f"bought {b}" if b else f"sold {n}" if n else "made no trades"
    if not s["open"] or not s["is_today"]:
        text = f"{'The market is closed. ' if not s['open'] else ''}On {day_name(s['day'])} I finished {size}. I {did}."
    else:
        word = "Great" if pct >= 1 else "Good" if pct >= .1 else "Rough" if pct <= -1 else "Weak" if pct <= -.1 else "Quiet"
        text = f"{word} day. I'm {size}. I {did}."
    near = [((x["price"] - x["levels"][0]) / x["price"] * 100, x["sym"]) for x in s["rows"] if x["levels"]]
    if near:
        gap, sym = min(near)
        text += f" {sym} is closest to its stop, {max(0, gap):.1f}% away."
    elif not s["rows"]:
        text += " I hold nothing."
    return text


def changes(s):
    """[(when, text)] since the last visit, newest first, or None when there was no earlier visit."""
    since = s.get("since")
    if not since:
        return None
    out = []
    for t in s["trades"]:
        if t["timestamp"] > since["at"]:
            col = G if t["type"] == "BUY" else R
            got = f"  {tint(t['realized_pnl'], rs(t['realized_pnl'], True))} {D}before costs{X}" if t.get("realized_pnl") is not None else ""
            out.append((t["timestamp"], f"{col}{'Bought' if t['type'] == 'BUY' else 'Sold'}{X} {t['quantity']:.0f} {t['symbol']} at {t['price']:,.2f}{got}"))
    for x in s["rows"]:
        was = (since.get("prices") or {}).get(x["sym"])
        move = (x["price"] / was - 1) * 100 if was else 0
        if abs(move) >= 3 and not x["old"]:
            out.append((s["now"].isoformat(), f"{x['sym']} {'rose' if move > 0 else 'fell'} {tint(move, f'{abs(move):.1f}%')}"))
    return sorted(out, reverse=True)


class Visits:
    """Remembers when the screen was last open, in one small file. A break of under 10 minutes counts as the same visit."""
    def __init__(self, path, now):
        self.path, old = path, load_json(path)
        try:
            gone = now - datetime.fromisoformat(old["at"])
            self.since = old.get("since") if gone < timedelta(minutes=10) else {k: old[k] for k in ("at", "prices")}
        except (KeyError, TypeError, ValueError, AttributeError):
            self.since = None

    def note(self, snap):
        try:
            with open(self.path + ".new", "w", encoding="utf-8") as fh:
                json.dump({"at": snap["now"].isoformat(), "prices": {x["sym"]: x["price"] for x in snap["rows"] if not x["old"]}, "since": self.since}, fh)
            os.replace(self.path + ".new", self.path)
        except OSError:
            pass                                                    # a screen that can't remember is still a screen


def spark(values, low, high):
    """A small line of bars, one per day."""
    gap = " " if len(values) <= 15 else ""
    return gap.join("▁▂▃▄▅▆▇█"[min(7, int((v - low) / (high - low) * 8)) if high > low else 3] for v in values)


def nifty_total(s, days):
    """NIFTY's move over these days in %, or None if one of them is unknown."""
    moves = [s["nifty_days"].get(d) for d in days]
    if not moves or None in moves:
        return None
    total = 1.0
    for m in moves:
        total *= 1 + m / 100
    return (total - 1) * 100


def week_report(s):
    """The week in a few lines: [(label, text)]. The week is the one of his last session."""
    if not s["day"]:
        return "", []
    last = date.fromisoformat(s["day"])
    monday = last - timedelta(days=last.weekday())
    inside = lambda d: monday.isoformat() <= d[:10] <= (monday + timedelta(days=4)).isoformat()
    sells = [t for t in s["trades"] if t["type"] == "SELL" and inside(t["timestamp"])]
    buys = [t for t in s["trades"] if t["type"] == "BUY" and inside(t["timestamp"])]
    out, seen_days = [], set()
    if s["who"] == "live":
        before = next((h for h in reversed(s["history"]) if h[0] < monday.isoformat()), None)
        mine = [h for h in s["history"] if inside(h[0])]
        seen_days = {h[0] for h in mine}
        if mine:
            start = before[1] if before else s["start"]
            gain = mine[-1][1] - start
            out.append(("Result", tint(gain, f"{rs(gain, True)} ({gain / start * 100:+.2f}%)") + f" {D}after costs, before tax{X}"))
            if before and before[2] and mine[-1][2]:
                n = (mine[-1][2] / before[2] - 1) * 100
                d = gain / start * 100 - n
                out.append(("NIFTY fund", f"{n:+.2f}%, so TOM was {tint(d, f'{abs(d):.2f} points ' + ('ahead' if d >= 0 else 'behind'))}"))
    else:
        mine = [(d, g) for d, g in s.get("days") or [] if inside(d)]
        seen_days = {d for d, _ in mine}
        if mine:
            out.append(("Result", tint(sum(g for _, g in mine), rs(sum(g for _, g in mine), True)) + f" {D}after costs and tax, {len(mine)} trading days{X}"))
            n, own = nifty_total(s, [d for d, _ in mine]), sum(g for _, g in mine) / s["start"] * 100
            if n is not None:
                out.append(("NIFTY", f"{n:+.2f}%, so TOM was {tint(own - n, f'{abs(own - n):.2f} points ' + ('ahead' if own >= n else 'behind'))}"))
    costs = sum(float(t.get("costs") or 0) for t in buys + sells)
    out.append(("Trades", f"bought {len(buys)}, sold {len(sells)}, costs {rs(costs)}"))
    calls = [(float(t.get("realized_pnl") or 0), f"sold {t['symbol']}") for t in sells if t["symbol"] not in s["rules"]["funds"]]
    calls += [(x["gain"], f"holding {x['sym']}, so far") for x in s["rows"] if x["levels"]]
    good, bad = max(calls, default=None), min(calls, default=None)
    tell = lambda c: f"{c[1]}: {tint(c[0], rs(c[0], True))} {D}before costs{X}"
    out.append(("Went well", tell(good) if good and good[0] > 0 else "nothing made money"))
    out.append(("Went badly", tell(bad) if bad and bad[0] < 0 else "nothing lost money"))
    end = last_trading_day(s["now"], s["rules"]["holiday"])
    lost = [d for d in (monday + timedelta(days=i) for i in range(5)) if d <= end and not s["rules"]["holiday"](d) and d.isoformat() not in seen_days]
    born = min([t["timestamp"][:10] for t in s["trades"]], default="")
    lost = [d for d in lost if d.isoformat() >= born]               # days before he existed aren't missing
    if lost:
        out.append(("Missing", f"{Y}{', '.join(f'{d:%a %d %b}' for d in lost)}: no record{X}"))
    return f"{monday:%a %d %b} to {monday + timedelta(days=4):%a %d %b}", out


# ---------- the cat: decoration only, it shows how today is going ----------
CAT_W = 12
MOODS = {"stuck": (R + B, "ALARM: something is stuck, see HEALTH"), "asleep": (D, "asleep, the market is closed"), "brake": (R, "hiding: close to the daily loss limit"),
         "pounce": (B, "pounced: he just bought"), "dance": (G, "dancing: up more than 1% today"), "happy": (G, "happy: up today"), "flat": ("", "calm: nothing much today"),
         "worried": (Y, "worried: down today"), "puzzled": (Y, "puzzled: today's result isn't known")}
CATS = {"live": {                                                   # the big cat, 4 lines
    "stuck": [[r"  /\_/\  !", r" ( O.O )", r" /|||||\ ", r"  W   W  |"], [r"  /\_/\ !!", r" ( O.O )", r" /|||||\ ", r"  W   W  /"]],
    "asleep": [["", r"          z", r"  /\_/\ ", r" ( -.- )___~"], [r"          Z", r"        z", r"  /\_/\ ", r" ( -.- )___~"]],
    "brake": [["", r"   /\_/\ ", r" _( O_O )_", r"|_________|"], ["", "", r" __/\_/\__", r"|__O___O__|"]],
    "pounce": [[r"  /\_/\ ", r" ( o.o )  .", r"  > ^ < ", r" (_____)~"], [r"    /\_/\ ", r"~__( >.< )", r"(____/ /_", r"       @"]],
    "dance": [[r"  /\_/\  *", r" ( ^o^ )", r"  /| |\ ", r" _/   \_ ~"], [r"* /\_/\ ", r" ( ^o^ )", r"  \| |/ ", r"~ _/ \_ "]],
    "happy": [[r"  /\_/\ ", r" ( ^.^ )", r"  > ~ <  )", r" (_____)_/"], [r"  /\_/\ ", r" ( ^.^ )", r"  > ~ < (", r" (_____)_)"]],
    "flat": [[r"  /\_/\ ", r" ( o.o )", r"  > ^ < ", r" (_____)~"]] * 3 + [[r"  /\_/\ ", r" ( -.- )", r"  > ^ < ", r" (_____)~"]],
    "worried": [[r"  ,_ _, ", r" ( o_o )", r"  > n < ", r" (_____)_"], [r"  ,_ _, ", r" ( o_o;)", r"  > n < ", r" (_____)_"]],
    "puzzled": [[r"  /\_/\ ?", r" ( o.O )", r"  > ^ < ", r" (_____)~"], [r"  /\_/\  ?", r" ( O.o )", r"  > ^ < ", r" (_____)~"]]},
    "intraday": {                                                   # the kitten, 3 lines
    "stuck": [[r" /\_/\  !", r" (O.O)", r" /|||\ "], [r" /\_/\ !!", r" (O.O)", r" /|||\ "]],
    "asleep": [["", r" /\_/\  z", r" (-.-)_~"], [r"        Z", r" /\_/\  z", r" (-.-)_~"]],
    "brake": [["", r" /\_/\ ", r"[(O_O)]"], ["", "", r"[_O_O_]"]],
    "pounce": [[r" /\_/\ ", r" (o.o) .", r' (")(")~'], [r"    /\_/\ ", r" ~__(>.<)", r"   /_/ @"]],
    "dance": [[r" /\_/\  *", r" (^o^)/", r" /   \ "], [r"*/\_/\ ", r" \(^o^)", r"  /  \ "]],
    "happy": [[r" /\_/\ ", r" (^.^)  )", r' (")(")_/'], [r" /\_/\ ", r" (^.^) (", r' (")(")_)']],
    "flat": [[r" /\_/\ ", r" (o.o)", r' (")(")~']] * 3 + [[r" /\_/\ ", r" (-.-)", r' (")(")~']],
    "worried": [[r" ,___, ", r" (o_o)", r' (")(")_'], [r" ,___, ", r" (o_o;)", r' (")(")_']],
    "puzzled": [[r" /\_/\ ?", r" (o.O)", r' (")(")~'], [r" /\_/\  ?", r" (O.o)", r' (")(")~']]}}


def mood(s):
    """One mood. Trouble comes first: a happy cat on a frozen screen would be a lie."""
    if s.get("mood"):                                               # the preview can ask for one
        return s["mood"]
    if any(lv == "bad" for lv, _ in s["health"]):
        return "stuck"
    if not s["open"]:
        return "asleep"
    began = float((s["state"].get("day_start") or {}).get("value") or 0)
    if s["loss_stop"] or s["is_today"] and began and (s["total"] / began - 1) * 100 <= -.75 * s["rules"]["day_loss"]:
        return "brake"
    if s.get("day_gain") is None or not s["is_today"] or s["rows"] and all(x["old"] for x in s["rows"]):
        return "puzzled"
    buys = [t["timestamp"] for t in s["trades"] if t["type"] == "BUY"]
    if buys and timedelta(0) <= s["now"] - datetime.fromisoformat(buys[-1]) <= timedelta(minutes=5):
        return "pounce"
    pct = s["day_gain"] / s["start"] * 100
    return "dance" if pct >= 1 else "happy" if pct >= .1 else "worried" if pct <= -.1 else "flat"


def cat_lines(s):
    frames = CATS[s["who"]][mood(s)]
    return [f"{MOODS[mood(s)][0]}{ln:<{CAT_W}}{X}" for ln in frames[int(s["now"].timestamp()) % len(frames)]]


# ---------- drawing ----------
PICK = "123456789abcdeg"                                          # the key that opens each stock's page
C = "\033[36m"


def draw_history(box, s, after):
    """The last 30 trading days. The bars are before tax; the percentages beside them are after costs and tax."""
    costs = f"Trading costs so far {rs(s['costs'])}"
    pct = lambda v: tint(v - s["start"], f"{(v / s['start'] - 1) * 100:+.2f}%")
    if s["who"] == "intraday":
        every = s.get("days") or []
        total, mine, index = 0.0, [], []
        for i, (d, g) in enumerate(every):
            total += g / s["start"] * 100
            mine.append(total)
            index.append(nifty_total(s, [x for x, _ in every[:i + 1]]))
        known = bool(index) and None not in index
        mine, index = mine[-30:], index[-30:]
        both = mine + (index if known else [])
        low, high = min(both, default=0), max(both, default=0)
        box.rule("DAY BY DAY", "each bar is the total so far")
        if not every:
            box.row(f"{D}no finished day yet{X}")
            box.row("")
        else:
            text = f"TOM     {C}{spark(mine, low, high)}{X}   {tint(total, f'{total:+.2f}%')}"
            for d, g in every[-3:][::-1]:                           # newest first, as many as fit
                more = f"   {day_name(d)} {tint(g, rs(g, True))}"
                if seen(text) + seen(more) <= box.w - 4:
                    text += more
            box.row(text)
            gap = total - index[-1] if known else 0
            box.row(f"NIFTY   {D}{spark(index, low, high)}{X}   {tint(index[-1], f'{index[-1]:+.2f}%')}   {tint(gap, f'TOM is {abs(gap):.2f} points ' + ('ahead' if gap >= 0 else 'behind'))}"
                    if known else f"NIFTY   {D}one of these days has no NIFTY figure{X}")
        box.row(f"{D}{costs}. TOM is after costs and tax, NIFTY is before them{X}")
        return
    days = s["history"][-30:]
    own = s["state"].get("nifty_gap") or {}
    lv = own.get("level")
    box.rule(f"SINCE {date.fromisoformat(days[0][0]).day} {date.fromisoformat(days[0][0]):%b}".upper() if days else "SO FAR", f"his own warning check: {G if lv == 'ok' else R + B}{lv}{X}" if lv else "")
    first = next((float(t["price"]) for t in s["trades"] if t["symbol"] == "NIFTYBEES" and t["type"] == "BUY"), 0)
    mine = [h[1] / s["start"] for h in days]
    index = [h[2] / first for h in days] if first and all(h[2] for h in days) else []
    low, high = min(mine + index, default=0), max(mine + index, default=0)
    box.row(f"TOM     {C}{spark(mine, low, high)}{X}   " + (pct(after) if after is not None else ""))
    gap = (after - s["nifty"]) / s["start"] * 100 if after is not None and s.get("nifty") is not None else None
    box.row(f"NIFTY   {D}{spark(index, low, high)}{X}   " + (f"{pct(s['nifty'])}   {tint(gap, f'TOM is {abs(gap):.2f} points ' + ('ahead' if gap >= 0 else 'behind'))}" if gap is not None else ""))
    box.row(f"{D}{costs}. Bars are before tax, the % after costs and tax{X}")


def draw_stock(box, s, x, room):
    """Everything about one holding on one page."""
    sym, meta = x["sym"], (s["state"].get("holdings_meta") or {}).get(x["sym"]) or {}
    buys = [t for t in s["trades"] if t["symbol"] == sym and t["type"] == "BUY"]
    box.rule(sym, "virtual money")
    got = tint(x["gain"], f"{rs(x['gain'], True)} ({x['pct']:+.1f}%)")
    out = [f"{x['qty']:.0f} shares worth {rs(x['price'] * x['qty'])}   {got} {D}before costs and tax{X}",
           f"Paid {x['avg']:,.2f} each, price now {x['price']:,.2f}" + (f"   {Y}old price{X}" if x["old"] else "")]
    if buys:
        out.append(f"Bought {', '.join(dict.fromkeys(day_name(t['timestamp'][:10]) for t in buys[-3:]))}")
    if x["levels"]:
        low, high, climbing = x["levels"]
        out += ["", bar(x, 41, s["who"] == "intraday"),
                f"Sells if it falls to {R}{low:,.2f}{X}, {(x['price'] - low) / x['price'] * 100:.1f}% below the price now" + (" (this stop climbs with the price)" if climbing else "")]
        out.append(f"Sells if it rises to {G}{high:,.2f}{X}" if s["who"] == "intraday" else "" if climbing else f"From {high:,.2f} his stop starts climbing behind the price")
    else:
        out.append("A long-term fund: he keeps it and has no stop on it")
    why = meta.get("reason_check") or {}
    words = {"TREND": "the price is above its 20-day average", "AVERAGES": "the 20-day average is above the 50-day one", "BREAKOUT": "it broke its 20-day high", "NEWS": "the news was good"}
    if why.get("names"):
        out += ["", f"{D}WHY HE BOUGHT IT{X}" + (f"   {D}checked {day_name(why['date'])}{X}" if why.get("date") else "")]
        out += [f"{Y}✗{X} {words.get(n, n)}: {Y}no longer true{X}" if n in (why.get("gone") or []) else f"{G}✓{X} {words.get(n, n)}" for n in why["names"]]
    e = next((e for e in reversed(s["journal"]) if e.get("symbol") == sym), None)
    if e:
        out += ["", f"{D}WHAT HE THINKS NOW{X}   {D}{day_name(e['decided_at'][:10])} {e['decided_at'][11:16]}{X}", plain((e.get("decision") or {}).get("reason"))]
        news = [n for n in (e.get("snapshot") or {}).get("news") or [] if float(n.get("relevance") or 0) >= .5 and n.get("published_at")]
        if news:
            n = max(news, key=lambda n: n["published_at"])
            out.append(f"{D}Latest news, {day_name(n['published_at'][:10])}:{X} {clean(n.get('title'), box.w - 34)}")
    for ln in out[:room - 1]:
        box.row(ln)


class Box:
    def __init__(self, width, colour):
        self.w, self.c, self.lines = width, colour, []

    def rule(self, title="", right="", ends="├┤"):
        left = f"─ {B}{title}{X}{self.c} " if title else "─"
        tail = f" {X}{right}{self.c} ─" if right else "─"
        if seen(left) + seen(tail) > self.w - 2:                    # a narrow window: the title matters more than the note
            tail = "─"
        fill = "─" * max(0, self.w - 2 - seen(left) - seen(tail))
        self.lines.append(f"{self.c}{ends[0]}{left}{fill}{tail}{ends[1]}{X}")

    def row(self, text="", right=""):
        room = self.w - 4 - (seen(right) + 1 if right else 0)
        if seen(text) > room:                       # never let a long line break the frame
            text = clean(text, room)
        gap = self.w - 4 - seen(text) - seen(right)
        self.lines.append(f"{self.c}│{X} {text}{' ' * gap}{right} {self.c}│{X}")


def bar(row, width, intraday):
    """A number line: -15% ───●───0───────── +15%. The ends are his levels against what he paid (0); the dot is the price now."""
    low, high, trailing = row["levels"]
    at = lambda p: min(width - 1, max(0, round((p - low) / (high - low) * (width - 1)))) if high > low else 0
    cells = ["─"] * width
    if low <= row["avg"] <= high:
        cells[at(row["avg"])] = f"{X}0{D}"
    near = (row["price"] - low) / (high - low) if high > low else 0
    i = at(row["price"])
    cells[i] = X + (B + R if near < .2 else B + G if row["pct"] >= 0 else B + Y) + "●" + X + D
    ends = [f"{(p / row['avg'] - 1) * 100:+.0f}%" for p in (low, high)]
    return f"{R}{ends[0]:>5}{X} {D}{''.join(cells)}{X} {G if intraday else D}{ends[1]:<5}{X}"


def draw_holdings(box, s, room):
    """The holdings in at most `room` lines, title included."""
    intraday, rows = s["who"] == "intraday", s["rows"]
    box.rule("HOLDING NOW", f"{len(rows)} stocks" if rows else "")
    if not rows:
        box.row(f"{D}Nothing. All in cash{', as it should be overnight' if intraday and not s['open'] else ''}.{X}")
        return
    inner = box.w - 4
    w = 21 if inner >= 90 else 11
    mid_w = w + 12
    box.row(f"{D}{'':13}{'BEFORE COSTS':>18}   {'HOW CLOSE HE IS TO SELLING':<{mid_w}}   {'' if intraday else 'WHY HE BOUGHT IT'}{X}" if w == 21 else f"{D}{'':13}{'BEFORE COSTS':>18}{X}")
    legend = room >= len(rows) + 3
    space = max(1, room - 2 - legend)
    shown = rows if len(rows) <= space else rows[:max(1, space - 1)]
    for x in shown:
        left = f"{B}{clean(x['sym'], 12):<12}{X} " + tint(x["gain"], f"{rs(x['gain'], True):>10} {x['pct']:+6.1f}%")
        mid = bar(x, w, intraday) if x["levels"] else f"{D}{clean('      long-term fund, no stop', mid_w):<{mid_w}}{X}"
        note = ""
        if x["old"]:
            note = f"{Y}old price{X}"
        elif x["levels"] and x["levels"][2]:
            note = f"{G}stop is climbing{X}"
        elif not intraday and x["why"]:
            names, gone = x["why"].get("names") or [], x["why"].get("gone") or []
            if names:
                note = f"{Y if gone else G}{len(names) - len(gone)} of {len(names)} reasons hold{X}"
        line = f"{left}   {mid}"
        box.row(line + (f"   {note}" if seen(line) + 3 + seen(note) <= inner else ""))
    if len(shown) < len(rows):
        box.row(f"{D}+ {len(rows) - len(shown)} more (make the window taller){X}")
    if legend:
        far = f"{G}right end{X}{D} sells, target hit" if intraday else "right end: his stop starts climbing"
        key = f"{B}●{X}{D} price now   {X}0{D} what he paid   {R}left end{X}{D} sells, stop hit   {far}{X}"
        box.row(key if seen(key) <= inner else f"{B}●{X}{D} now   {X}0{D} paid   {R}left{X}{D} = stop, he sells{X}")


def last_batch(s):
    if not s["journal"]:
        return "", []
    minute = max(e.get("decided_at", "")[:16] for e in s["journal"])
    held = {r["sym"] for r in s["rows"]}

    def rank(e):
        d = e.get("decision") or {}
        if d.get("action") == "SELL" and e.get("symbol") not in held and not (e.get("execution") or {}).get("quantity"):
            return 4, e.get("symbol") or ""                        # he can't sell what he doesn't own: not news
        return (0 if (e.get("execution") or {}).get("quantity") else 1 if d.get("action") in ("BUY", "SELL") else 2 if e.get("symbol") in held else 3, e.get("symbol") or "")
    return minute, sorted((e for e in s["journal"] if e.get("decided_at", "")[:16] == minute), key=rank)


def decision_line(e, width, held=None):
    d, guard = e.get("decision") or {}, e.get("guard") or {}
    act, why = str(d.get("action", "?")).replace("Action.", ""), d.get("reason", "")
    done = bool((e.get("execution") or {}).get("quantity"))
    if guard.get("approved") is False:
        act, why = "SKIP", guard.get("reason") or why
    elif act in ("BUY", "SELL") and not done:
        act = "WANT " + act
    elif act == "HOLD" and held is not None and e.get("symbol") not in held:
        act = "WAIT"
    col = G if act == "BUY" else R if act == "SELL" else Y if act == "SKIP" else D
    return f"{col}{act:<9}{X} {clean(e.get('symbol'), 12):<12} {clean(plain(why), width - 23)}"


def trade_line(s, t, width):
    col = G if t["type"] == "BUY" else R
    when = t["timestamp"][11:16] if t["timestamp"][:10] == s["now"].date().isoformat() else date.fromisoformat(t["timestamp"][:10]).strftime("%d %b")
    end = tint(t["realized_pnl"], f"{rs(t['realized_pnl'], True)} before costs") if t.get("realized_pnl") is not None else ""
    return f"{D}{when:<6}{X} {col}{t['type']:<4}{X} {t['quantity']:>5.0f} {clean(t['symbol'], 12):<12} at {t['price']:>9,.2f}   {end}"


def draw(s, width, height, view="home"):
    """The whole screen as a list of lines, never wider or taller than the window."""
    cfg, who = WHO[s["who"]], s["who"]
    width = min(max(width - 1, 60), 100)
    box = Box(width, cfg["colour"])
    now, inner = s["now"], width - 4
    light = f"{G}● OPEN{X}" if s["open"] else f"{D}○ CLOSED{X}"
    nxt = next_look(who, now, s["open"])
    box.rule(cfg["title"], f"{light}  {now:%a %H:%M:%S}" + (f"  {nxt}" if nxt else ""), "╭╮")
    a, head = s.get("after"), []
    if a is None:
        head.append(f"{B}{rs(s['total'])}{X}  {Y}before tax: the tax sum failed{X}")
    else:
        pct = (a / s["start"] - 1) * 100
        head.append(f"{B}{rs(a)}{X}  {tint(pct, ('▲' if pct >= 0 else '▼') + f' {pct:+.2f}%')}  {D}if all sold now, after costs and tax{X}")
    fd = (s["state"].get("fd") or {}).get("since") if who == "live" else None
    label = "Today" if s["is_today"] else f"Last session ({day_name(s['day'])})" if s["day"] else "Today"
    gain = s.get("day_gain")
    bits = [f"{label} " + (f"{D}not known{X}" if gain is None else tint(gain, rs(gain, True)) + f" {D}{'after tax' if who == 'intraday' else 'before tax'}{X}"),
            f"Cash {rs(s['cash'])}" + (f" {D}({rs(s['rules']['fd'])} is his FD){X}" if fd else "")]
    if who == "intraday" and s["open"]:
        bits.append(f"Bought {s['bought']} of {s['rules']['max_buys']}" + (", buying is over for today" if now.strftime("%H:%M") > s["rules"]["buy_until"] else ""))
    head.append("   ".join(bits))
    head += [f"{B}{ln}{X}" for ln in textwrap.wrap(f'"{the_day(s)}"', max(40, inner - CAT_W - 2))[:2]]
    pet = cat_lines(s) if height >= 28 and all(seen(x) + CAT_W + 1 <= inner for x in head) else []      # the numbers always come first
    if pet:
        head[0] += f"   {D}virtual money{X}" if seen(head[0]) + 16 + CAT_W + 1 <= inner else ""
        head += [""] * (len(pet) - len(head))
        for i, text in enumerate(head):
            box.row(text, pet[i] if i < len(pet) else "")
    else:
        for i, text in enumerate(head):
            box.row(text, f"{D}virtual money{X}" if i == 0 and seen(text) + 14 <= inner else "")
    top, foot = len(box.lines), 4                                  # foot: health rule + line, bottom rule, keys
    room = max(6, height - 1 - top - foot)

    minute, batch = last_batch(s)
    need, tall = len(s["rows"]) + 3 if s["rows"] else 2, 4
    if view == "home" and room - tall >= need + 4:                  # every holding comes before the chart
        draw_history(box, s, a)
        room -= tall
    if view == "home":
        hold = max(3, min(need, room - 4)) if s["rows"] else 2
        draw_holdings(box, s, hold)
        left = room - hold
        news = changes(s)
        if news is None:
            box.rule("LAST TRADES", "your first visit, so nothing to compare yet")
            rows = [trade_line(s, t, inner) for t in reversed(s["trades"][-3:])] or [f"{D}none yet{X}"]
        else:
            at = s["since"]["at"]
            box.rule("SINCE YOU LAST LOOKED", at[11:16] if at[:10] == now.date().isoformat() else f"{day_name(at[:10])} {at[11:16]}")
            stamp = lambda w: w[11:16] if w[:10] == now.date().isoformat() else date.fromisoformat(w[:10]).strftime("%d %b")
            rows = [f"{D}{stamp(w):<7}{X} {text}" for w, text in news] or [f"{D}Nothing changed{X}"]
        most = max(1, min(5, (left - 2) // 2))
        if len(rows) > most:
            rows = rows[:most - 1] + [f"{D}+ {len(rows) - most + 1} more, press t{X}"]
        for text in rows:
            box.row(text)
        left -= len(rows) + 1
        if left >= 2:
            box.rule("WHAT HE THOUGHT", (f"{minute[11:16]}" if minute[:10] == now.date().isoformat() else f"{day_name(minute[:10])} {minute[11:16]}") + f", {len(batch)} stocks  [m]" if minute else "")
            for e in batch[:min(left - 1, 8)]:
                box.row(decision_line(e, inner, {x["sym"] for x in s["rows"]}))
            if not batch:
                box.row(f"{D}no look yet{X}")
    elif view == "watch":
        syms, held = s["watch"].get("symbols") or [], {r["sym"] for r in s["rows"]}
        box.rule("WATCHLIST", f"{len(syms)} stocks" + (f", {day_name(s['watch']['date'])}" if syms else ""))
        lines = []
        for i, x in enumerate(syms, 1):
            p = s["scores"].get(x)
            lines.append(f"{i:>2} {B}{clean(x, 12):<12}{X} " + (f"{p[0]:>3.0f} pts  {D}{clean(p[1], inner - 32)}{X}" if p else "") + (f" {G}held{X}" if x in held else ""))
        if len(lines) > room - 1:                                   # unscored names go side by side
            plain = [f"{i:>2} {x}" for i, x in enumerate(syms, 1) if x not in s["scores"]]
            lines = [ln for ln, x in zip(lines, syms) if x in s["scores"]]
            lines += ["".join(f"{p:<18}" for p in plain[i:i + inner // 18]).rstrip() for i in range(0, len(plain), inner // 18)]
        for ln in (lines or [f"{D}not chosen yet (08:45 on trading days){X}"])[:room - 1]:
            box.row(ln)
    elif view == "trades":
        box.rule("ALL TRADES", f"newest first, {len(s['trades'])} in total")
        for t in list(reversed(s["trades"]))[:room - 1] or []:
            box.row(trade_line(s, t, inner))
    elif view == "think":
        box.rule("WHAT HE THOUGHT", f"{day_name(minute[:10])} {minute[11:16]}, {len(batch)} stocks" if minute else "")
        for e in batch[:room - 1]:
            box.row(decision_line(e, inner, {x["sym"] for x in s["rows"]}))

    elif view == "own":
        box.rule("POSITIONS", f"{len(s['rows'])} stocks")
        box.row(f"{D}{'':14}{'SHARES':>7}{'PAID':>10}{'PRICE':>10}{'VALUE':>11}{'SELLS AT':>10}   {'REASONS GONE' if who == 'live' else ''}{X}")
        for key_, x in zip(PICK, s["rows"][:room - 3]):
            gone = (x["why"] or {}).get("gone") or []
            words = {"TREND": "trend", "AVERAGES": "averages", "BREAKOUT": "breakout", "NEWS": "news"}
            extra = f"{Y}{', '.join(words.get(g, g) for g in gone)}{X}" if gone else ""
            stop = f"{x['levels'][0]:>10,.2f}" if x["levels"] else f"{'no stop':>10}"
            box.row(f"{C}{key_}{X} {B}{clean(x['sym'], 12):<12}{X}{x['qty']:>7.0f}{x['avg']:>10,.2f}{x['price']:>10,.2f}{rs(x['price'] * x['qty']):>11}{stop}   {extra}")
        box.row(f"{D}Press a stock's number to open its page{X}" if s["rows"] else f"{D}He holds nothing right now{X}")
    elif view.startswith("stock:"):
        i = PICK.find(view[6:])
        if 0 <= i < len(s["rows"]):
            draw_stock(box, s, s["rows"][i], room)
        else:
            box.rule("STOCK")
            box.row(f"{D}No stock with that number. Press p for the list{X}")
    elif view == "sales":
        box.rule("WAS HE RIGHT TO SELL?", "newest first")
        box.row(f"{D}{'':7} {'':12} {'SOLD AT':>10} {'PRICE NOW' if who == 'live' else 'LATER THAT DAY':>15}{X}")
        for x in s["sales"][:room - 3]:
            moved = f"{x['move']:>+7.1f}%" if x["later"] else ""
            later = f"{x['later']:>15,.2f} {tint(0 if abs(x['move']) < 2 else -x['move'], moved)}" if x["later"] else f"{'-':>15} {'':8}"
            box.row(f"{D}{date.fromisoformat(x['day']):%d %b} {X} {clean(x['sym'], 12):<12} {x['sold']:>10,.2f} {later}   {x['verdict'][0]}{x['verdict'][1]}{X}")
        if not s["sales"]:
            box.row(f"{D}No stock sold yet{X}")
        box.row(f"{D}Too early = it rose 2% or more after he sold. Good sale = it fell 2% or more{X}")
    elif view == "week":
        title, lines = week_report(s)
        box.rule("THE WEEK", title)
        for label_, text in lines[:room - 1]:
            box.row(f"{D}{label_:<12}{X} {text}")

    box.rule("HEALTH")
    icon = {"ok": f"{G}✓{X}", "warn": f"{Y}!{X}", "bad": f"{R}{B}✗{X}", "idle": f"{D}·{X}"}
    tone = {"ok": "", "warn": Y, "bad": R + B, "idle": D}
    parts = sorted(s["health"], key=lambda h: ("bad", "warn", "ok", "idle").index(h[0]))
    line, extra = "", None
    for lv, text in parts:                                          # problems come first, so a narrow window cuts the good news
        bit = f"{icon[lv]} {tone[lv]}{text}{X}"
        if seen(line) + seen(bit) + 3 <= inner:
            line += ("   " if line else "") + bit
        elif extra is None and lv in ("bad", "warn"):
            extra = bit                                             # a problem that doesn't fit gets its own line, never dropped silently
    box.row(line)
    if extra and len(box.lines) + 3 <= height - 1:
        box.row(extra)
    say = MOODS[mood(s)]
    box.rule("", f"{say[0]}{'cat' if who == 'live' else 'kitten'}: {say[1]}" if pet else "", "╰╯")
    names = (("h", "ome", "home"), ("w", "atchlist", "watch"), ("t", "rades", "trades"), ("m", "ind", "think"), ("p", "ositions", "own"), ("s", "ales", "sales"), ("f", "riday report", "week"), ("q", "uit", ""))
    keys = "  " + "  ".join(f"{B if view == v else D}[{k}]{rest}{X}" for k, rest, v in names)
    box.lines.append(keys if seen(keys) <= width else f"  {D}Keys: h w t m p s f, q to quit{X}")
    return box.lines[:max(1, height - 1)]


# ---------- the real sums, from TOM's own code ----------
def real_sums(who):
    """The tax and cost sums from this TOM's own files, as a function the screen can call."""
    if who == "intraday":
        import day_tax
        from tom.costs import trade_costs

        def sums(acct, prices, rows, today, day, quote, files, memory):
            opened = sum(r["gain"] - trade_costs(r["sym"], "SELL", r["qty"], r["price"])["total"] for r in rows)
            try:
                t = day_tax.summary(acct, day, opened)
                days = []
                for d in sorted({x["timestamp"][:10] for x in acct.get("transactions", [])}):
                    past = {**acct, "transactions": [x for x in acct["transactions"] if x["timestamp"][:10] <= d]}
                    days.append((d, day_tax.summary(past, d, opened if d == day else 0.0)["day_after"]))
                return {"after": float(acct.get("starting_capital", 100000.0)) + t["after"], "day_gain": t["day_after"], "days": days}
            except Exception:
                return {"after": None, "day_gain": None}
        return sums
    from tom import tax

    def sums(acct, prices, rows, today, day, quote, files, memory):
        out = {"after": None, "nifty": None}
        try:
            d, start = date.fromisoformat(today), float(acct.get("starting_capital", 100000.0))
            out["after"] = tax.estimate(acct, prices, d)["after_tax"]
            first = next((t for t in acct["transactions"] if t.get("symbol") == "NIFTYBEES" and t.get("type") == "BUY"), None)
            p = prices.get("NIFTYBEES") or price_for("NIFTYBEES", quote, files, memory)[0]
            if first and p:
                out["nifty"] = tax.index_after_tax(start, float(first["price"]), p, date.fromisoformat(first["timestamp"][:10]), d)
        except Exception:
            pass                                                    # an estimate must never break the screen
        return out
    return sums


def real_rules(who):
    """The limits TOM really trades by, read from his own code, so the screen can't disagree with him."""
    import nse_live
    if who == "intraday":
        from tom import intraday as day
        return {"stop": day.LIMITS.stop_loss_pct, "target": day.TARGET_PCT, "max_buys": day.MAX_BUYS_A_DAY, "day_loss": day.LIMITS.max_daily_loss_pct, "funds": set(),
                "buy_until": f"{day.LAST_ENTRY:%H:%M}", "holiday": nse_live.is_nse_holiday}
    from tom.costs import break_even_price
    from tom.settings import CoreSatellitePlan, FdPlan, RiskLimits
    lim = RiskLimits()
    return {"stop": lim.stop_loss_pct, "trail_from": lim.trail_activate_pct, "trail": lim.trail_pct, "fd": FdPlan().amount, "break_even": lambda q, avg: break_even_price("X", q, avg), "holiday": nse_live.is_nse_holiday, "day_loss": lim.max_daily_loss_pct,
            "funds": {s for b in CoreSatellitePlan().buckets for s in b.candidates}}


# ---------- keys and the loop ----------
class Keys:
    """Single key presses, without Enter. Puts the terminal back as it was."""
    def __enter__(self):
        self.old = None
        if os.name != "nt" and sys.stdin.isatty():
            import termios
            import tty
            self.old = termios.tcgetattr(sys.stdin)
            tty.setcbreak(sys.stdin)
        return self

    def __exit__(self, *_):
        if self.old:
            import termios
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self.old)

    def get(self, wait):
        if os.name == "nt":
            import msvcrt
            end = time.time() + wait
            while time.time() < end:
                if sys.stdin.isatty() and msvcrt.kbhit():
                    return msvcrt.getwch().lower()
                time.sleep(.05)
            return ""
        import select
        if self.old and select.select([sys.stdin], [], [], wait)[0]:
            got = os.read(sys.stdin.fileno(), 16)
            if not got:                                             # the window is gone
                return "q"
            return "" if len(got) > 1 and got[:1] == b"\x1b" else got[:1].decode("ascii", "ignore").lower()      # arrows and F-keys do nothing
        if not self.old:
            time.sleep(wait)
        return ""


def refresh(snap, now, read_at, every, is_open=None, error=""):
    """The last reading, judged at this moment, so a screen that stopped getting data can't keep looking healthy."""
    s = {**snap, "now": now}
    if is_open:
        s["open"] = is_open()
    s["health"] = health(s["who"], s, now)
    behind = (now - read_at).total_seconds()
    if error or behind > 3 * every + 30:
        s["health"].insert(0, ("bad", f"SCREEN STUCK, data from {read_at:%H:%M}" + (f": {clean(error, 40)}" if error else "")))
    return s


def show(get_snap, clock, every=60, is_open=None):
    """Read in the background every `every` seconds; redraw in place each second and at once on a key press."""
    box, stop = {"snap": None, "error": "", "at": None}, threading.Event()

    def reader():
        while not stop.is_set():
            try:
                box.update(snap=get_snap(), error="", at=clock())
            except Exception as e:
                box["error"] = f"{type(e).__name__}: {e}"
            stop.wait(every)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not sys.stdout.isatty():                                     # piped: one plain picture, then stop
        print("\n".join(ANSI.sub("", ln) for ln in draw(get_snap(), 101, 45)))
        return
    sys.stderr.flush()
    errors, hush = os.dup(2), os.open(os.devnull, os.O_WRONLY)
    os.dup2(hush, 2)                                                # background messages must not scribble over the screen
    views = {"h": "home", "w": "watch", "t": "trades", "m": "think", "p": "own", "s": "sales", "f": "week", **{k: f"stock:{k}" for k in PICK}, "\x1b": "home"}
    view, size, last, tick = "home", None, [], 0
    threading.Thread(target=reader, daemon=True).start()
    sys.stdout.write("\033[?1049h\033[?25l\033[2J")                  # own screen, no blinking cursor
    try:
        with Keys() as keys:
            while True:
                cols, rows = shutil.get_terminal_size((100, 40))
                if cols < 62 or rows < 18:
                    lines = ["Make this window bigger to see TOM."[:cols - 1]]
                elif box["snap"]:
                    try:
                        lines = draw(refresh(box["snap"], clock(), box["at"], every, is_open, box["error"]), cols, rows, view)
                    except Exception as e:                          # one odd record must never close the screen
                        lines = [f"{R}Can't draw this view: {clean(f'{type(e).__name__}: {e}', cols - 30)}{X}", "Press h for home, q to quit."]
                else:
                    lines = [f"{R}Can't read TOM's files: {clean(box['error'], cols - 30)}{X}" if box["error"] else "Loading TOM's screen..."]
                full = (cols, rows, len(lines)) != size or tick % 30 == 0
                if full:
                    sys.stdout.write("\033[H" + "".join(ln + "\033[K\r\n" for ln in lines) + "\033[J")
                else:                                               # only what changed: less to send, so a slow link can't fall behind
                    sys.stdout.write("".join(f"\033[{i};1H{ln}\033[K" for i, (ln, was) in enumerate(zip(lines, last), 1) if ln != was))
                size, last, tick = (cols, rows, len(lines)), lines, tick + 1
                sys.stdout.flush()
                k = keys.get(1)
                if k == "q":
                    break
                view = views.get(k, view)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        os.dup2(errors, 2)
        sys.stdout.write("\033[?25h\033[?1049l")
        sys.stdout.flush()


def main():
    who = "intraday" if os.path.basename(HERE) == "tom_intraday" else "live"
    sys.path.insert(0, HERE)
    os.chdir(HERE)
    os.environ.pop("FYERS_APP_ID", None)                            # FYERS requests belong to TOM, whoever starts this screen
    import nse_live
    import virtual_trading
    from tom.engine import DEFAULT_DATA_DIR, now_ist
    sums, rules, memory = real_sums(who), real_rules(who), {}

    visits = Visits(os.path.join(HERE, "cockpit_seen.json"), now_ist())

    def snap():
        s = build(who, read_files(DEFAULT_DATA_DIR, HERE, *((600_000,) if who == "live" else (3_000_000, memory))), virtual_trading.get_quote, sums, rules, now_ist(), nse_live.is_market_open(), memory, visits.since)
        visits.note(s)
        return s
    show(snap, now_ist, int(sys.argv[1]) if len(sys.argv) > 1 else 60, nse_live.is_market_open)


if __name__ == "__main__":
    main()
