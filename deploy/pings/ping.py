"""A phone ping for every trade of both TOMs, and one message each evening. A separate program that only READS their files: no TOM code, rule
or limit changes, the TOMs never see each other through it, and if it fails they never notice. No FYERS, no AI, virtual money only.

  ping.py             ping every trade not reported yet (the first run only marks old trades as seen)
  ping.py --evening   the day's message, once a day
  ping.py --status    a few words on each TOM, every 2 hours (10, 12, 14)
  ping.py --test      one test ping
  ping.py --preview   print the last pings and the evening message; sends nothing
Setting (from /etc/tom_ping.env, root-only): PING_TOPIC, a long random name. It works like a password: whoever knows it can read the pings."""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

HERE, HOME = os.path.dirname(os.path.abspath(__file__)), os.path.expanduser("~")
IST = timezone(timedelta(hours=5, minutes=30))
TOMS = {"live": ("Live TOM", os.path.join(HOME, "tom")), "intraday": ("Intraday TOM", os.path.join(HOME, "tom_intraday"))}
STATE = os.path.join(HOME, "tom_pings", "state.json")


def send(title, text, topic=None):
    data = json.dumps({"topic": topic or os.environ["PING_TOPIC"], "title": title, "message": text}).encode()
    req = urllib.request.Request("https://ntfy.sh/", data=data, headers={"Content-Type": "application/json", "User-Agent": "ping"})
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def trades(folder):
    with open(os.path.join(folder, "tom_data", "users", "tom", "virtual_trading.json"), encoding="utf-8") as fh:
        return [t for t in json.load(fh)["transactions"] if t.get("type") in ("BUY", "SELL")]


def key(t):
    return "|".join(str(t.get(k)) for k in ("timestamp", "type", "symbol", "quantity", "price"))


def reasons(folder, max_bytes=6_000_000):
    """[(time, symbol, action, his reason)] for the looks that ended in a trade."""
    out, path = [], os.path.join(folder, "tom_data", "journal.jsonl")
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, os.path.getsize(path) - max_bytes))
            for ln in fh:
                if b'"execution": {' not in ln:
                    continue
                try:
                    e = json.loads(ln)
                    out.append((datetime.fromisoformat(e["decided_at"]), e["symbol"], e["decision"]["action"], e["decision"]["reason"]))
                except (ValueError, KeyError, TypeError):
                    pass
    except OSError:
        pass
    return out


def why(t, looks, plain):
    at = datetime.fromisoformat(t["timestamp"])
    near = [(at - w, r) for w, s, a, r in looks if s == t["symbol"] and a == t["type"] and timedelta(0) <= at - w <= timedelta(minutes=30)]
    if not near:
        return ""
    reason = min(near)[1]
    m = re.match(r"Rotation: .*freeing its slot for (\S+)", reason)
    if m:
        return f"It had stalled, so he swapped it for {m[1]}"
    if reason.startswith("Rotation in"):
        return f"He liked it more than {re.search(r'took (.+?).s slot', reason)[1]}" if re.search(r"took (.+?).s slot", reason) else "He liked it more than one he held"
    text = plain(reason)
    return text if len(text) <= 110 else text[:109] + "…"


def rs(v, sign=False):
    import cockpit
    return cockpit.rs(v, sign)


def line(t, looks, plain):
    text = f"{float(t['quantity']):g} {t['symbol']} at Rs {float(t['price']):,.2f}"
    if t["type"] == "SELL" and t.get("realized_pnl") is not None:
        text += f", {rs(float(t['realized_pnl']), True)} before costs"
    reason = why(t, looks, plain)
    return text + (f"\n{reason}" if reason else "")


def compose(name, new, looks, plain):
    """One ping for one look: [(title, text)]. Trades made together come together (Intraday TOM sells everything at once)."""
    out = []
    for side, word in (("SELL", "sold"), ("BUY", "bought")):
        ts = [t for t in new if t["type"] == side]
        if len(ts) == 1:
            out.append((f"{name} {word} {ts[0]['symbol']}", line(ts[0], looks, plain)))
        elif ts:
            made = [float(t["realized_pnl"]) for t in ts if t.get("realized_pnl") is not None]
            total = f", {rs(sum(made), True)} before costs" if side == "SELL" and made else ""
            out.append((f"{name} {word} {len(ts)} stocks{total}", "\n".join(line(t, looks, plain) for t in ts)))
    return out


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def save(state, path):
    with open(path + ".new", "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(path + ".new", path)


def check(toms=TOMS, state_path=STATE, sender=send):
    """Ping what is new. Marked only after the ping went out, so a failure is tried again next minute."""
    import cockpit
    state, said = load(state_path), []
    for who, (name, folder) in toms.items():
        try:
            ts = trades(folder)
        except (OSError, ValueError, KeyError):
            said.append(f"{name}: account not readable this minute")
            continue
        if who not in state:
            state[who] = [key(t) for t in ts]
            save(state, state_path)
            said.append(f"{name}: {len(ts)} earlier trades marked as seen")
            continue
        seen = set(state[who])
        new = [t for t in ts if key(t) not in seen]
        if not new:
            continue
        looks = reasons(folder)
        for side in ("SELL", "BUY"):
            group = [t for t in new if t["type"] == side]
            for title, text in compose(name, group, looks, cockpit.plain):
                try:
                    sender(title, text)
                except OSError as e:
                    said.append(f"ping failed ({type(e).__name__}), trying again next minute")
                    return "; ".join(said)
                state[who] += [key(t) for t in group]
                save(state, state_path)
                said.append(title)
    return "; ".join(said)


def ask_day(folder):
    """That TOM's own sums (tax, costs, NIFTY), worked out in his own folder by a separate process."""
    r = subprocess.run([os.path.join(TOMS["live"][1], ".venv", "bin", "python"), "-B", "-W", "ignore", os.path.join(HERE, "day.py"), folder], capture_output=True, text=True, timeout=120)
    return json.loads(r.stdout.strip().splitlines()[-1])


def evening_text(days):
    """days: {name: facts or None}. Every % is after costs and tax unless it says otherwise."""
    out = []
    for name, d in days.items():
        if not d:
            out.append(f"{name}: I couldn't work out his day. Open his cockpit.")
            continue
        if not d["ran"]:
            out.append(f"{name}: DID NOT RUN today. Please check.")
            continue
        gain = "result not known" if d["gain"] is None else f"{rs(d['gain'], True)} today, {'after' if d['gain_after_tax'] else 'before'} tax"
        total = "" if d["total"] is None else f"\nSo far {d['total']:+.2f}% after costs and tax" + (f" (NIFTY {d['nifty']:+.2f}%{d['nifty_note']})" if d["nifty"] is not None else "")
        did = f"\nBought {', '.join(d['bought']) or 'nothing'}. Sold {', '.join(d['sold']) or 'nothing'}."
        out.append(f"{name}: {gain}{total}{did}")
    return "\n\n".join(out)


def status_text(days, now):
    """A few words for each TOM. days: {name: (facts or None, minutes between his looks)}."""
    out = []
    for name, (d, every) in days.items():
        short = name.split()[0]
        if not d:
            out.append(f"{short}: can't read him right now")
            continue
        try:
            quiet = now - datetime.fromisoformat(d["looked"]) > timedelta(minutes=every + 10)
        except (ValueError, TypeError):
            quiet = True
        if quiet or not d["ran"]:
            out.append(f"{short}: NOT LOOKING since {d['looked'][11:16] if d['looked'][:10] == now.date().isoformat() else 'before today'}. Tell Jen")
            continue
        held = sorted(d["holds"], key=lambda h: h[1])
        gain = "?" if d["gain"] is None else rs(d["gain"], True) + ("" if d["gain_after_tax"] else " before tax")
        end = "no stocks" if not held else f"{len(held)} stock{'s' if len(held) > 1 else ''}, best {held[-1][0]} {held[-1][1]:+.1f}%" + (f", worst {held[0][0]} {held[0][1]:+.1f}%" if len(held) > 1 else "")
        out.append(f"{short}: {gain}. {end}")
    return "\n".join(out)


def status(now=None, state_path=STATE, sender=send, ask=ask_day, toms=TOMS, holidays=None):
    now = now or datetime.now(IST)
    off = load(os.path.join(toms["live"][1], "nse_holidays.json")).get("holidays", {}) if holidays is None else holidays
    state, slot = load(state_path), f"{now:%Y-%m-%d %H}"
    if now.weekday() > 4 or now.date().isoformat() in off or state.get("status") == slot:
        return "nothing to send"
    days = {}
    for who, (name, folder) in toms.items():
        try:
            days[name] = (ask(folder), 15 if who == "live" else 5)
        except Exception:
            days[name] = (None, 0)
    sender(f"TOMs at {now:%H:%M}", status_text(days, now))
    state = load(state_path)                                       # the every-minute job may have saved meanwhile
    state["status"] = slot
    save(state, state_path)
    return "status sent"


def evening(now=None, state_path=STATE, sender=send, ask=ask_day, toms=TOMS, holidays=None):
    now = now or datetime.now(IST)
    today = now.date().isoformat()
    off = load(os.path.join(toms["live"][1], "nse_holidays.json")).get("holidays", {}) if holidays is None else holidays
    state = load(state_path)
    if now.weekday() > 4 or today in off or state.get("evening") == today:
        return "nothing to send"
    days = {}
    for name, folder in toms.values():
        try:
            days[name] = ask(folder)
        except Exception:
            days[name] = None
    sender(f"TOM's day, {now.day} {now:%b}", evening_text(days) + "\n\nVirtual money.")
    state["evening"] = today
    save(state, state_path)
    return "evening message sent"


def main(argv):
    sys.path.insert(0, TOMS["live"][1])                             # the cockpit's plain words and Rs style (read only)
    sys.dont_write_bytecode = True
    import cockpit
    if argv[:1] == ["--preview"]:
        for name, folder in TOMS.values():
            ts, looks = trades(folder), reasons(folder)
            for title, text in compose(name, [t for t in ts if t["timestamp"][:10] == ts[-1]["timestamp"][:10]], looks, cockpit.plain):
                print(f"[{title}]\n{text}\n")
        print(evening_text({name: ask_day(folder) for name, folder in TOMS.values()}))
        print("\n" + status_text({name: (ask_day(folder), 15 if who == "live" else 5) for who, (name, folder) in TOMS.items()}, datetime.now(IST).replace(hour=15, minute=29)))
        return 0
    if not re.fullmatch(r"[A-Za-z0-9_-]{18,64}", os.environ.get("PING_TOPIC", "")):
        print("not set up: no ping topic")
        return 1
    if argv[:1] == ["--test"]:
        send("TOM pings work", "You'll get one for each buy or sell, and one message each evening. Virtual money.")
        print("test ping sent")
        return 0
    try:
        said = evening() if argv[:1] == ["--evening"] else status() if argv[:1] == ["--status"] else check()
        if not argv[:1]:                                             # every minute: unusual moves of every TOM (23 Dec, Akshar)
            try:
                sys.path.insert(0, HERE)
                import unusual
                more = unusual.check(send)
                said = "; ".join(x for x in (said, more) if x)
            except Exception as e:                                   # never let it stop the trade pings
                said = "; ".join(x for x in (said, f"unusual pings failed ({type(e).__name__})") if x)
            try:                                                     # live rule checker (24 Dec, Akshar): read-only, own files only
                if HERE not in sys.path:
                    sys.path.insert(0, HERE)
                import rules
                more = rules.check(send)
                said = "; ".join(x for x in (said, more) if x)
            except Exception as e:                                   # never let it stop the trade or unusual pings
                said = "; ".join(x for x in (said, f"rule checks failed ({type(e).__name__})") if x)
    except OSError as e:
        print(f"failed ({type(e).__name__})")
        return 1
    if said:
        print(said)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
