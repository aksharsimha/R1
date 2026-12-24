"""LIVE RULE CHECKER for all three paper TOMs (Akshar, 24 Dec 2026: "a read-only guard that checks rules every look").

READ-ONLY. It reads each TOM's own files and changes nothing: no TOM code, no account, no state, no orders. It writes only
two files of its own, both in ~/tom_pings: rules_state.json (which pings went out today) and rules_today.json (the report the
laptop shows with rules.cmd). No FYERS, no news, no AI, no internet except the ping itself. Virtual money only.

The three TOMs stay separate: each one's files are read on their own and checked against his own rules; nothing of one is
ever written anywhere another could see.

Checks (each TOM, every minute, from his own files):
  cash      cash never below zero (now, and after every trade today)
  ledger    holdings and cash rebuilt from his trade list match his account (shares, average price, profit on sales)
  fees      the costs on every trade match the fee model in his own costs.py
  match     every trade today has its line in his journal, and every journal trade is in the account
  hours     no buy outside his hours (Live/TV1 09:15-15:30; Intraday OPEN_FROM..14:30 and the buy ladder)
  slots     no more stocks than his slots (Live/TV1 11; Intraday 5, at most 5 buys a day)
  flat      Intraday: nothing left from an earlier day, flat by 15:20
  stop      a price through the stop (or Intraday's +3% target) was acted on at that same look
  size      no stock bigger than his limit right after a buy (Live/TV1 10%, Intraday 18%), with a small margin
  brake     no buy after the day's 2% loss
  value     his recorded value = cash + holdings at the prices of that look (small tolerance)
  nifty     no fake NIFTY 0.0 (NIFTYZERO / SIGNFLIP)
  bv1       BV1's chance is between 0 and 1 or empty; Live: BV1 never steers when NIFTY is unknown
  prices    a price agrees with its own day change; no move beyond 20% (CROSSWIRE / split)
  frozen    prices not all standing still for 3 looks (STOPCLOCK)
  times     trade, journal and value times go forward and are IST
  looking   his last look is not overdue (a look missed by 7+ minutes)
  logs      no ERROR / ALARM / crash / STILL HOLDING line in today's log

Called by ping.py every minute (09:00-16:59 weekdays): the report is written each run; pings only 09:15-15:30, one per rule
per TOM per day, at most 3 a minute.   python3 rules.py --preview [YYYY-MM-DDTHH:MM]   prints the report, sends nothing.
"""
import importlib.util
import json
import math
import os
import sys
from datetime import date, datetime, time, timedelta, timezone

HOME = os.path.expanduser("~")
IST = timezone(timedelta(hours=5, minutes=30))
PINGS = os.path.join(HOME, "tom_pings")
STATE = os.path.join(PINGS, "rules_state.json")
REPORT = os.path.join(PINGS, "rules_today.json")
ANCHORS = frozenset({"NIFTYBEES", "MON100", "MAFANG", "MASPTOP50", "MONQ50"})
PINGS_A_MINUTE = 3

# His rules, copied from his code (a person updates them here when the code changes). Dates = from when a rule applies.
TOMS = {
    "live": {"name": "Live TOM", "folder": "tom", "stop": 15.0, "slots": 11, "max_pos": 10.0, "every": 15,
             "first": time(9, 15), "last": time(15, 15), "buy_from": time(9, 15), "buy_until": time(15, 30),
             "bv1": True, "bv1_silent_rule": True, "equity": True},
    "tv1": {"name": "TV1", "folder": "tom_tv1", "stop": 15.0, "slots": 11, "max_pos": 10.0, "every": 15,
            "first": time(9, 37), "last": time(15, 22), "buy_from": time(9, 15), "buy_until": time(15, 30),
            "bv1": True, "bv1_silent_rule": False, "equity": True},     # TV1 = the 22 Dec code: no SIGNFLIP fix, on purpose
    "intraday": {"name": "Intraday", "folder": "tom_intraday", "stop": 2.0, "target": 3.0, "slots": 5, "max_pos": 18.0,
                 "every": 5, "first": time(9, 28), "last": time(15, 28), "buy_until": time(14, 30), "max_buys": 5,
                 "bv1": False, "equity": False, "intraday": True},
}
# Intraday's opening and buy ladder (intraday.py OPEN_FROM, BUY_LADDER). Newest first: (from day, open from, ladder).
INTRADAY_RULES = (("2026-12-24", time(9, 50), ((time(10, 30), 2), (time(12, 0), 4), (time(14, 30), 5))),
                  ("2000-01-01", time(9, 45), None))
LABELS = {
    "cash": "Cash below zero", "ledger": "Holdings don't match his trades", "fees": "Fees don't add up",
    "match": "Trade and journal disagree", "hours": "Buy outside his hours", "slots": "Too many stocks or buys",
    "flat": "Intraday not flat", "stop": "Stop or target not acted on", "size": "Position too big",
    "brake": "Bought after the 2% daily loss", "value": "Value doesn't add up", "nifty": "Fake NIFTY 0.0",
    "bv1": "BV1 out of line", "prices": "Odd price", "frozen": "Prices frozen", "times": "Times out of order",
    "looking": "Not looking", "logs": "Alarm in his log",
}
LOG_WORDS = ("ERROR:", "ALARM:", "cycle crashed", "Traceback", "STILL HOLDING")
CREDITS = ("INTEREST", "DIVIDEND")      # entries that only add cash (tom/fd.py pays FD interest as type INTEREST)


# ---------------------------------------------------------------- reading (never writing) his files

def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _ts(text):
    """An ISO time as an aware datetime, or None."""
    try:
        t = datetime.fromisoformat(str(text))
        return t if t.tzinfo else None
    except ValueError:
        return None


def _date_in(line, key=b'"decided_at": "'):
    i = line.find(key)
    return line[i + len(key):i + len(key) + 10].decode("ascii", "replace") if i >= 0 else None


def rows_of_day(path, day, key=b'"decided_at": "', max_bytes=12_000_000):
    """The lines of a growing .jsonl whose time starts with `day`, parsed. Finds the day by halving the file (it grows in time
    order), so a 40 MB journal costs only today's part. Bad lines are skipped."""
    try:
        size = os.path.getsize(path)
        fh = open(path, "rb")
    except OSError:
        return []
    with fh:
        lo, hi = 0, size
        while hi - lo > 65536:
            mid = (lo + hi) // 2
            fh.seek(mid)
            fh.readline()
            d = None
            for _ in range(5):
                ln = fh.readline()
                if not ln:
                    break
                d = _date_in(ln, key)
                if d:
                    break
            if d is None or d >= day:
                hi = mid
            else:
                lo = mid
        fh.seek(lo)
        if lo:
            fh.readline()
        out, read = [], 0
        for ln in fh:
            read += len(ln)
            if read > max_bytes:
                break
            d = _date_in(ln, key)
            if d is None or d < day:
                continue
            if d > day:
                break
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out


def _tail_lines(path, max_bytes):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            start = max(0, fh.tell() - max_bytes)
            fh.seek(start)
            raw = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return raw[1:] if start else raw


def _costs_module(root, who):
    """His own fee model (tom/costs.py of his folder), loaded read-only under a private name; None if it can't load."""
    path = os.path.join(root, "tom", "costs.py")
    name = f"_rules_costs_{who}"
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True      # never leave a .pyc in his folder
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        sys.modules.pop(name, None)
        return None
    finally:
        sys.dont_write_bytecode = keep


class Ctx:
    """One TOM's files as of `now` (history=True: a past day replayed from today's files, state-based checks skipped)."""

    def __init__(self, who, cfg, home, now, history=False):
        self.who, self.cfg, self.now, self.history = who, cfg, now, history
        self.name = cfg["name"]
        self.root = os.path.join(home, cfg["folder"])
        data = os.path.join(self.root, "tom_data")
        self.day = now.date().isoformat()
        self.account = _load(os.path.join(data, "users", "tom", "virtual_trading.json"))
        try:
            self.state = _load(os.path.join(data, "state.json"))
        except (OSError, ValueError):
            self.state = {}
        entries = self.account.get("transactions", [])
        all_tx = [t for t in entries if t.get("type") in ("BUY", "SELL")]
        self.all_tx = all_tx
        self.credits = [t for t in entries if t.get("type") in CREDITS]                 # FD interest is paid in like this
        self.unknown = sorted({str(t.get("type")) for t in entries if t.get("type") not in ("BUY", "SELL") + CREDITS})
        before = (lambda t: (_ts(t) or now) <= now) if history else (lambda t: True)   # a replayed day sees nothing later
        self.tx = [t for t in all_tx if before(t.get("timestamp"))]
        self.credits = [c for c in self.credits if before(c.get("timestamp"))]
        self.rows = [r for r in rows_of_day(os.path.join(data, "journal.jsonl"), self.day) if before(r.get("decided_at"))]
        self.equity = []
        if cfg.get("equity"):
            eq = []
            for x in _tail_lines(os.path.join(data, "equity.jsonl"), 200_000):
                try:                                    # review fix: a half-written last line is skipped, not a whole-TOM error
                    e = json.loads(x)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    eq.append(e)
            self.equity = [e for e in eq if before(e.get("at"))]
        self.meetings = []
        if cfg.get("bv1"):
            self.meetings = [m for m in rows_of_day(os.path.join(data, "bv1_meetings.jsonl"), self.day, b'"at": "')
                             if before(m.get("at"))]
        try:
            self.cache = _load(os.path.join(self.root, "price_cache.json"))
        except (OSError, ValueError):
            self.cache = {}
        self.log, keep = [], False              # review fix: a Traceback's undated lines belong to the dated line above them
        for ln in _tail_lines(os.path.join(data, "runner.log"), 400_000):
            if ln[:4].isdigit() and ln[4:5] == "-":
                keep = ln.startswith(self.day) and (not history or ln[11:16] <= now.strftime("%H:%M"))
            if keep:
                self.log.append(ln if ln.startswith(self.day) else f"{self.day} --:--:--,--- {ln}")
        try:                                    # review fix: the look whose cycle has not saved yet (journal ahead of the account)
            self.open_look = None if history else (str(self.state.get("last_cycle_at") or "")[:16] or None)
        except AttributeError:
            self.open_look = None
        self.start = float(self.account.get("starting_capital") or 100000.0)
        self._looks = None

    def looks(self):
        """[(look time 'YYYY-MM-DDTHH:MM', {symbol: row})] for today, in order."""
        if self._looks is None:
            by = {}
            for r in self.rows:
                by.setdefault(str(r.get("decided_at", ""))[:16], {}).setdefault(r.get("symbol"), []).append(r)
            self._looks = sorted(by.items())
        return self._looks


def replay(start, tx, credits=()):
    """Walk his trade list: yields (trade, cash after, holdings after {sym: [qty, cost]}, realized pnl expected).
    `credits` (FD interest) are added to cash at their time."""
    cash, held = float(start), {}
    credits = sorted(credits, key=lambda c: str(c.get("timestamp", "")))
    for t in tx:
        while credits and str(credits[0].get("timestamp", "")) <= str(t.get("timestamp", "")):
            cash += float(credits.pop(0).get("value") or 0.0)
        q, p, c = float(t["quantity"]), float(t["price"]), float(t.get("costs") or 0.0)
        sym = t["symbol"]
        qty, cost = held.get(sym, [0.0, 0.0])
        pnl = None
        if t["type"] == "BUY":
            cash -= q * p + c
            held[sym] = [qty + q, cost + q * p]
        else:
            avg = cost / qty if qty > 0 else 0.0
            pnl = (p - avg) * q
            cash += q * p - c
            left = qty - q
            if left <= 1e-9:
                held.pop(sym, None)
            else:
                held[sym] = [left, cost - avg * q]
        yield t, cash, {s: list(v) for s, v in held.items()}, pnl


def holdings_at(ctx, when):
    """Cash and holdings just before `when` (trades with an earlier time), rebuilt from his trade list."""
    cash, held = ctx.start, {}
    for t, c, h, _ in replay(ctx.start, ctx.tx):
        if (_ts(t.get("timestamp")) or when) >= when:
            break
        cash, held = c, h
    cash += sum(float(c.get("value") or 0.0) for c in ctx.credits if (_ts(c.get("timestamp")) or when) < when)   # FD interest
    return cash, held


def look_time(ctx, key):
    return datetime.fromisoformat(key).replace(tzinfo=IST)


def intraday_rules(day):
    for since, open_from, ladder in INTRADAY_RULES:
        if day >= since:
            return open_from, ladder
    return INTRADAY_RULES[-1][1:]


def _exec_rows(ctx):
    return [r for r in ctx.rows if r.get("execution")]


def _decided_at(ctx, t, used):
    """The look a trade came from: its journal row (same stock, side, shares, price), else None."""
    for i, r in enumerate(ctx.rows):
        ex = r.get("execution") or {}
        if i in used or r.get("symbol") != t["symbol"] or (r.get("decision") or {}).get("action") != t["type"]:
            continue
        try:
            if abs(float(ex.get("quantity")) - float(t["quantity"])) < 1e-6 and abs(float(ex.get("price")) - float(t["price"])) < 0.011:
                used.add(i)
                return _ts(r.get("decided_at"))
        except (TypeError, ValueError):
            continue
    return None


def _pending(ctx, key):
    """True for a look whose cycle is still running (live mode): its journal rows are written before the account is saved."""
    return bool(ctx.open_look) and key > ctx.open_look


def today_tx(ctx):
    return [t for t in ctx.tx if str(t.get("timestamp", ""))[:10] == ctx.day]


# ---------------------------------------------------------------- the checks: each returns [(detail)] of breaks, or None = can't check

def check_cash(ctx):
    out = []
    if not ctx.history and float(ctx.account.get("cash", 0.0)) < -0.01:
        out.append(f"cash is Rs {float(ctx.account['cash']):,.2f}")
    for t, cash, _, _ in replay(ctx.start, ctx.tx, ctx.credits):
        if cash < -0.01 and str(t.get("timestamp", ""))[:10] == ctx.day:
            out.append(f"cash fell to Rs {cash:,.2f} after {t['type']} {t['symbol']} at {str(t['timestamp'])[11:16]}")
            break
    return out


def check_ledger(ctx):
    out, cash, held = [], ctx.start, {}
    if ctx.unknown:
        out.append(f"his account has entries the checker doesn't know: {', '.join(ctx.unknown)}")
    for t, cash, held, pnl in replay(ctx.start, ctx.tx, ctx.credits):
        if pnl is not None and t.get("realized_pnl") is not None and abs(float(t["realized_pnl"]) - pnl) > 0.5:
            if str(t.get("timestamp", ""))[:10] == ctx.day:
                out.append(f"sale of {t['symbol']} at {str(t['timestamp'])[11:16]} says profit Rs {float(t['realized_pnl']):,.2f}, "
                           f"his trades give Rs {pnl:,.2f}")
    if ctx.history or len(ctx.tx) != len(ctx.all_tx):
        return out
    acct = {s: h for s, h in (ctx.account.get("holdings") or {}).items() if float(h.get("quantity") or 0) > 1e-9}
    for s in sorted(set(acct) | set(held)):
        q, cost = held.get(s, [0.0, 0.0])
        a = acct.get(s) or {}
        aq, aavg = float(a.get("quantity") or 0.0), float(a.get("average_cost") or 0.0)
        if abs(aq - q) > 1e-6:
            out.append(f"{s}: account holds {aq:g}, his trades give {q:g}")
        elif q > 0 and abs(aavg - cost / q) > max(0.01, 0.0001 * aavg):
            out.append(f"{s}: average price {aavg:,.2f} in the account, {cost / q:,.2f} from his trades")
    last_trade = str(ctx.tx[-1].get("timestamp", "")) if ctx.tx else ""
    cash += sum(float(c.get("value") or 0.0) for c in ctx.credits if str(c.get("timestamp", "")) > last_trade)
    if abs(float(ctx.account.get("cash", 0.0)) - cash) > 1.0:
        out.append(f"cash Rs {float(ctx.account.get('cash', 0.0)):,.2f} in the account, Rs {cash:,.2f} from his trades")
    return out


def check_fees(ctx):
    mod = _costs_module(ctx.root, ctx.who)
    if mod is None:
        return None
    out = []
    for t in ctx.tx:
        try:
            want = mod.trade_costs(t["symbol"], t["type"], float(t["quantity"]), float(t["price"]))["total"]
        except Exception:
            return None
        got = float(t.get("costs") or 0.0)
        if abs(want - got) > 0.02:
            out.append(f"{t['type']} {t['symbol']} {str(t['timestamp'])[:16].replace('T', ' ')}: charged Rs {got:,.2f}, "
                       f"his fee model says Rs {want:,.2f}")
        if t.get("value") is not None and abs(float(t["value"]) - float(t["quantity"]) * float(t["price"])) > 0.05:
            out.append(f"{t['type']} {t['symbol']}: value Rs {float(t['value']):,.2f} is not shares x price")
    return out[:5]


def check_match(ctx):
    out, used = [], set()
    for t in today_tx(ctx):
        if _decided_at(ctx, t, used) is None and t["symbol"] not in ANCHORS:
            out.append(f"{t['type']} {t['symbol']} at {str(t['timestamp'])[11:16]} has no journal line")
    for i, r in enumerate(ctx.rows):
        if _pending(ctx, str(r.get("decided_at", ""))[:16]):
            continue                            # his cycle writes the journal first and saves the account at its end
        if r.get("execution") and i not in used:
            out.append(f"journal says {(r.get('decision') or {}).get('action')} {r.get('symbol')} at "
                       f"{str(r.get('decided_at'))[11:16]}, not in the account")
    return out


def check_hours(ctx):
    out, used = [], set()
    d = ctx.now.date()
    if ctx.cfg.get("intraday"):
        open_from, ladder = intraday_rules(ctx.day)
        lo, hi = open_from, ctx.cfg["buy_until"]
    else:
        lo, hi, ladder = ctx.cfg["buy_from"], ctx.cfg["buy_until"], None
    buys = []
    for t in today_tx(ctx):
        if t["type"] != "BUY":
            continue
        at = _decided_at(ctx, t, used)
        ts = _ts(t["timestamp"]).astimezone(IST)
        when = (at or ts).astimezone(IST)
        late = (when - timedelta(minutes=0 if at else 3)).time()
        if d.weekday() > 4:
            out.append(f"bought {t['symbol']} on a weekend")
        elif when.time() < lo or late > hi:
            out.append(f"bought {t['symbol']} at {ts:%H:%M} (allowed {lo:%H:%M}-{hi:%H:%M})")
        buys.append((when, t["symbol"]))
    if ladder:
        seen = []
        for when, sym in sorted(buys):
            if sym not in seen:
                seen.append(sym)
            most = next((m for until, m in ladder if when.time() <= until), ctx.cfg.get("max_buys", 5))
            if len(seen) > most:
                out.append(f"buy no. {len(seen)} ({sym}) at {when:%H:%M}; the ladder allows {most} by then")
    return out


def check_slots(ctx):
    out, worst = [], (0, "")
    for t, _, held, _ in replay(ctx.start, ctx.tx):
        if str(t.get("timestamp", ""))[:10] != ctx.day:
            continue
        n = len([s for s in held if s not in ANCHORS])
        if n > worst[0]:
            worst = (n, str(t["timestamp"])[11:16])
    if worst[0] > ctx.cfg["slots"]:
        out.append(f"{worst[0]} stocks held at {worst[1]}; his limit is {ctx.cfg['slots']}")
    if ctx.cfg.get("intraday"):
        names = list(dict.fromkeys(t["symbol"] for t in today_tx(ctx) if t["type"] == "BUY"))
        if len(names) > ctx.cfg["max_buys"]:
            out.append(f"{len(names)} different buys today ({', '.join(names)}); the limit is {ctx.cfg['max_buys']}")
    return out


def check_flat(ctx):
    if not ctx.cfg.get("intraday"):
        return None
    out = []
    _, before = holdings_at(ctx, datetime.combine(ctx.now.date(), time(0, 0), IST))
    held_now = holdings_at(ctx, ctx.now + timedelta(seconds=1))[1]
    old = sorted(s for s in before if s in held_now)
    if old and ctx.now.time() >= time(10, 0):
        out.append(f"still holds {', '.join(old)} from an earlier day (should go at the first look)")
    if held_now and ctx.now.time() >= time(15, 20):
        out.append(f"still holds {', '.join(sorted(held_now))} at {ctx.now:%H:%M} (square-off is 15:10)")
    return out


def check_stop(ctx):
    out, frozen = [], set((ctx.state.get("split_frozen") or {}) if not ctx.history else ())
    stop, target = ctx.cfg["stop"], ctx.cfg.get("target")
    looks = ctx.looks()
    tx_today = today_tx(ctx)
    for key, rows in looks:
        if _pending(ctx, key):
            continue                            # that look's rows may be half written
        when = look_time(ctx, key)
        _, held = holdings_at(ctx, when)
        bought_today = {t["symbol"] for t in tx_today if t["type"] == "BUY" and _ts(t["timestamp"]) < when}
        for sym, (qty, cost) in held.items():
            if sym in ANCHORS or sym in frozen or sym not in rows or qty <= 0:
                continue
            avg = cost / qty
            p = rows[sym][0].get("price")
            try:
                p = float(p)
            except (TypeError, ValueError):
                continue
            acted = any((r.get("decision") or {}).get("action") == "SELL" for r in rows[sym])
            if acted:
                continue
            if p <= avg * (1 - stop / 100.0) * (1 - 0.0005):
                out.append(f"{sym} at Rs {p:,.2f} is {(p / avg - 1) * 100:.1f}% below cost at {key[11:]}, no sale tried (stop -{stop:g}%)")
            elif target and sym in bought_today and p >= avg * (1 + target / 100.0) * (1 + 0.0005) \
                    and when.time() < time(15, 10):
                out.append(f"{sym} at Rs {p:,.2f} is +{(p / avg - 1) * 100:.1f}% at {key[11:]}, target +{target:g}% not taken")
    return list(dict.fromkeys(out))[:5]


def _value_at(ctx, key):
    """His value at a look: the equity row of that look (Live/TV1), else cash + holdings at that look's prices (Intraday)."""
    if ctx.cfg.get("equity"):
        for e in ctx.equity:
            if str(e.get("at", ""))[:16] == key and e.get("value"):
                return float(e["value"])
        return None
    rows = dict(ctx.looks()).get(key) or {}
    cash, held = holdings_at(ctx, look_time(ctx, key))
    total = cash
    for sym, (qty, cost) in held.items():
        try:
            total += qty * float(rows[sym][0]["price"])
        except (KeyError, TypeError, ValueError, IndexError):
            return None
    return total


def _day_start(ctx):
    """His value at the day's first look: from his state (today), or rebuilt when a past day is replayed."""
    ds = ctx.state.get("day_start") or {}
    if not ctx.history and ds.get("date") == ctx.day and ds.get("value"):
        return float(ds["value"])
    if ctx.history:
        if ctx.cfg.get("equity"):
            first = [e for e in ctx.equity if str(e.get("at", ""))[:10] == ctx.day and e.get("value")]
            return float(first[0]["value"]) if first else None
        cash, held = holdings_at(ctx, datetime.combine(ctx.now.date(), time(0, 0), IST))
        return cash if not held else None
    return None


def _base_before(ctx, key):
    """His value just before the look `key`: the last equity row before it (Live/TV1), or cash + holdings at it (Intraday)."""
    if ctx.cfg.get("equity"):
        rows = [e for e in ctx.equity if str(e.get("at", ""))[:16] < key and e.get("value")]
        return float(rows[-1]["value"]) if rows else None
    return _value_at(ctx, key) or _day_start(ctx)


def check_size(ctx):
    out, used = [], set()
    for t, _, held, _ in replay(ctx.start, ctx.tx):
        if t["type"] != "BUY" or t["symbol"] in ANCHORS or str(t.get("timestamp", ""))[:10] != ctx.day:
            continue
        at = _decided_at(ctx, t, used)
        key = (at or _ts(t["timestamp"])).astimezone(IST).strftime("%Y-%m-%dT%H:%M")
        base = _base_before(ctx, key)
        if not base:
            continue
        qty, _ = held.get(t["symbol"], [0.0, 0.0])
        pct = qty * float(t["price"]) / base * 100
        if pct > ctx.cfg["max_pos"] + 1.5:
            out.append(f"{t['symbol']} is {pct:.1f}% of him after the buy at {key[11:]} (limit {ctx.cfg['max_pos']:g}%)")
    return out


def check_brake(ctx):
    out, used = [], set()
    start = _day_start(ctx)
    if not start:
        return None
    looks = [k for k, _ in ctx.looks()]
    for t in today_tx(ctx):
        if t["type"] != "BUY" or t["symbol"] in ANCHORS:
            continue
        at = _decided_at(ctx, t, used)
        if at is None:
            continue
        key = at.astimezone(IST).strftime("%Y-%m-%dT%H:%M")
        if ctx.cfg.get("equity"):
            # review fix: his guard uses the value at THIS look's prices. The value row of this look (written after the
            # trades; they change it only by their costs) is the closest record of that. The previous look's value alone
            # could ping a false break when the market climbed back above -2% in between, so both must show the loss.
            prev = [k for k in looks if k < key]
            vp, vc = (_value_at(ctx, prev[-1]) if prev else None), _value_at(ctx, key)
            v = max(x for x in (vp, vc) if x) if vc else None
        else:
            v = _value_at(ctx, key)
        if v and (1 - v / start) * 100 >= 2.2:
            out.append(f"bought {t['symbol']} at {key[11:]} while down {(1 - v / start) * 100:.1f}% on the day")
    return out


def check_value(ctx):
    if ctx.history:
        return None
    if not ctx.cfg.get("equity"):              # Intraday: day-start value must be the cash he started the day with
        start = _day_start(ctx)
        if start is None:
            return None
        midnight = datetime.combine(ctx.now.date(), time(0, 0), IST)
        cash, held = holdings_at(ctx, midnight)
        if held:
            return None
        return [] if abs(start - cash) <= 1.0 else [f"day starts at Rs {start:,.2f} but he had Rs {cash:,.2f} in cash and no stocks"]
    today = [e for e in ctx.equity if str(e.get("at", ""))[:10] == ctx.day and e.get("value")]
    if not today:
        return None
    e = today[-1]
    at = _ts(e["at"])
    key = str(e["at"])[:16]
    cash, held = holdings_at(ctx, at + timedelta(minutes=4))          # trades of that look are in the value
    rows = dict(ctx.looks()).get(key) or {}
    total = cash
    for sym, (qty, _) in held.items():
        p = None
        if sym == "NIFTYBEES" and e.get("benchmark"):
            p = float(e["benchmark"])
        elif sym in rows:
            p = rows[sym][0].get("price")
        else:
            c = ctx.cache.get(sym) or ctx.cache.get(f"{sym}.NS") or {}
            if c.get("price") and abs(float(c.get("ts") or 0) - at.timestamp()) <= 60 * 60:     # live TOM refreshes this cache slowly
                p = c["price"]
        if not p:
            return None                         # a price of that look is not in his files: can't check
        total += qty * float(p)
    v = float(e["value"])
    if abs(total - v) > max(250.0, 0.004 * v):          # catches a holding left out (HOLEINSUM), not a tick
        return [f"{key[11:]}: recorded Rs {v:,.0f}, cash + holdings give Rs {total:,.0f}"]
    return []


def check_nifty(ctx):
    out = []
    looks = ctx.looks()
    vals = []
    for key, rows in looks:
        flat = [r for rs in rows.values() for r in rs]
        pcts = [(r.get("snapshot") or {}).get("market_change_pct") for r in flat]
        known = [p for r, p in zip(flat, pcts) if p is not None and (r.get("snapshot") or {}).get("market_known") is not False]
        vals.append((key, known))
    for i, (key, known) in enumerate(vals):
        if not known or 0.0 not in known:
            continue
        others = [p for p in known if p != 0.0]
        if others:
            mid = sorted(others)[len(others) // 2]
            if abs(mid) >= 0.05:
                out.append(f"{key[11:]}: {known.count(0.0)} of its rows say NIFTY 0.0 while the rest of that look says {mid:+.2f}")
                continue
        else:
            near = [v for j in (i - 1, i + 1) if 0 <= j < len(vals) for v in vals[j][1][:1]]
            if near and all(abs(v) >= 0.15 for v in near):
                out.append(f"{key[11:]}: NIFTY 0.0 at the whole look, {', '.join(f'{v:+.2f}' for v in near)} around it")
    return out


def check_bv1(ctx):
    if not ctx.cfg.get("bv1"):
        return None
    out = []
    for m in ctx.meetings:
        c = m.get("chance")
        if c is None:
            continue
        try:
            c = float(c)
        except (TypeError, ValueError):
            out.append(f"{m.get('symbol')} {str(m.get('at'))[11:16]}: chance '{m.get('chance')}' is not a number")
            continue
        if not math.isfinite(c) or not 0.0 <= c <= 1.0:
            out.append(f"{m.get('symbol')} {str(m.get('at'))[11:16]}: chance {c} is outside 0..1")
    if ctx.cfg.get("bv1_silent_rule"):
        rows = {(str(r.get("decided_at"))[:16], r.get("symbol")): r for r in ctx.rows}
        for m in ctx.meetings:
            r = rows.get((str(m.get("at"))[:16], m.get("symbol")))
            if r and m.get("chance") is not None and (r.get("snapshot") or {}).get("market_known") is False:
                out.append(f"{m.get('symbol')} {str(m.get('at'))[11:16]}: BV1 steered while NIFTY was unknown (SIGNFLIP)")
    return list(dict.fromkeys(out))[:5]


def check_prices(ctx):
    out = []
    for r in ctx.rows:
        s = r.get("snapshot") or {}
        try:
            p, prev = float(r.get("price")), float(s.get("previous_close"))
        except (TypeError, ValueError):
            continue
        if p <= 0 or prev <= 0:
            out.append(f"{r.get('symbol')} {str(r.get('decided_at'))[11:16]}: price {p} / previous close {prev}")
            continue
        move = (p / prev - 1) * 100
        if abs(move) > 20.5:
            out.append(f"{r.get('symbol')} {str(r.get('decided_at'))[11:16]}: {move:+.1f}% on the day (beyond a 20% band)")
        dc = s.get("day_change_pct")
        if dc is not None and abs(float(dc) - move) > 0.1:
            out.append(f"{r.get('symbol')} {str(r.get('decided_at'))[11:16]}: day change {float(dc):+.2f}% but its prices give {move:+.2f}%")
    return list(dict.fromkeys(out))[:5]


def check_frozen(ctx):
    looks = ctx.looks()[-3:]
    if len(looks) < 3:
        return []
    maps = [{s: rs[0].get("price") for s, rs in rows.items()} for _, rows in looks]
    common = set(maps[0]) & set(maps[1]) & set(maps[2])
    if len(common) >= 5 and all(maps[0][s] == maps[1][s] == maps[2][s] for s in common):
        return [f"all {len(common)} prices the same at {', '.join(k[11:] for k, _ in looks)}"]
    return []


def check_times(ctx):
    out = []

    def walk(items, what):
        last = None
        for text in items:
            t = _ts(text)
            if t is None or t.utcoffset() != timedelta(hours=5, minutes=30):
                out.append(f"{what} time '{text}' is not IST")
                return
            if last and t < last - timedelta(seconds=1):
                out.append(f"{what} time {str(text)[:16].replace('T', ' ')} comes after {last:%H:%M:%S}")
                return
            if t > ctx.now + timedelta(minutes=2):
                out.append(f"{what} time {str(text)[:16].replace('T', ' ')} is in the future")
                return
            last = t
    walk([t.get("timestamp") for t in ctx.tx if str(t.get("timestamp", ""))[:10] == ctx.day], "trade")
    walk([r.get("decided_at") for r in ctx.rows], "journal")
    walk([e.get("at") for e in ctx.equity if str(e.get("at", ""))[:10] == ctx.day], "value")
    walk([m.get("at") for m in ctx.meetings], "BV1")
    return out


def check_looking(ctx):
    if ctx.history:
        return None
    first, last, every = ctx.cfg["first"], ctx.cfg["last"], ctx.cfg["every"]
    grace = timedelta(minutes=7)
    t = ctx.now
    due = datetime.combine(t.date(), first, IST)
    if t < due + grace or t.time() > (datetime.combine(t.date(), last) + grace).time():
        return []
    slot = due
    while slot + timedelta(minutes=every) <= min(t - grace, datetime.combine(t.date(), last, IST)):
        slot += timedelta(minutes=every)
    seen = _ts(ctx.state.get("last_cycle_at"))
    if seen is None or seen < slot - timedelta(seconds=30):
        when = f"{seen.astimezone(IST):%H:%M}" if seen and seen.date() == t.date() else "before today"
        return [f"last look {when}; the {slot:%H:%M} look is {int((t - slot).total_seconds() // 60)} min overdue"]
    return []


def check_logs(ctx):
    hits = [ln for ln in ctx.log if any(w in ln for w in LOG_WORDS)]
    if not hits:
        return []
    first = hits[0][11:].strip()
    return [f"{len(hits)} alarm line(s) today, first: {first[:140]}"]


CHECKS = (("cash", check_cash), ("ledger", check_ledger), ("fees", check_fees), ("match", check_match),
          ("hours", check_hours), ("slots", check_slots), ("flat", check_flat), ("stop", check_stop),
          ("size", check_size), ("brake", check_brake), ("value", check_value), ("nifty", check_nifty),
          ("bv1", check_bv1), ("prices", check_prices), ("frozen", check_frozen), ("times", check_times),
          ("looking", check_looking), ("logs", check_logs))


def run(now=None, home=HOME, toms=TOMS, history=False):
    """Every check for every TOM: the report. Each check is wrapped: one failure never stops the others."""
    now = now or datetime.now(IST)
    rep = {"at": now.isoformat(timespec="seconds"), "paper_money": True, "toms": {}, "breaks": []}
    for who, cfg in toms.items():
        res = {}
        try:
            ctx = Ctx(who, cfg, home, now, history)
        except Exception as e:
            rep["toms"][who] = {"name": cfg["name"], "error": f"files not readable ({type(e).__name__})"}
            continue
        for rule, fn in CHECKS:
            try:
                got = fn(ctx)
            except Exception as e:
                res[rule] = {"ok": None, "detail": f"check failed ({type(e).__name__}: {str(e)[:80]})"}
                continue
            if got is None:
                res[rule] = {"ok": None, "detail": "can't check from his files"}
            elif got:
                res[rule] = {"ok": False, "detail": "; ".join(got)[:600]}
                rep["breaks"].append({"tom": who, "name": cfg["name"], "rule": rule, "label": LABELS[rule], "detail": got[0][:300]})
            else:
                res[rule] = {"ok": True, "detail": ""}
        rep["toms"][who] = {"name": cfg["name"], "checks": res, "looks_today": len(ctx.looks()), "trades_today": len(today_tx(ctx))}
    return rep


# ---------------------------------------------------------------- the only writes: two files of its own, in ~/tom_pings

def _write(path, obj):
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(PINGS):
        raise PermissionError(f"rules.py writes only in {PINGS}")
    with open(path + ".new", "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1)
    os.replace(path + ".new", path)


def _holidays(home):
    try:
        return set(_load(os.path.join(home, "tom", "nse_holidays.json")).get("holidays", {}))
    except (OSError, ValueError, AttributeError):
        return set()


def check(sender, now=None, home=HOME, state_path=None, report_path=None):
    """Called by ping.py every minute. Writes the report; pings each new break once a day (market hours, 3 a minute)."""
    state_path, report_path = state_path or STATE, report_path or REPORT
    now = now or datetime.now(IST)
    if now.weekday() > 4 or now.date().isoformat() in _holidays(home) or not time(9, 0) <= now.time() <= time(16, 59):
        return ""
    rep = run(now, home)
    try:
        state = _load(state_path)
    except (OSError, ValueError):
        state = {}
    day = now.date().isoformat()
    sent = [k for k in state.get("sent", []) if k.split("|")[1:2] == [day]]
    said = []
    if time(9, 15) <= now.time() <= time(15, 30):
        for b in rep["breaks"]:
            k = f"{b['rule']}|{day}|{b['tom']}"
            if k in sent:
                continue
            if len(said) >= PINGS_A_MINUTE:
                break
            try:
                sender(f"Rule check: {b['name']}", f"{b['label']}. {b['detail']}\nNothing was changed. Paper money.")
            except OSError as e:
                said.append(f"rule ping failed ({type(e).__name__})")
                break
            sent.append(k)
            _write(state_path, {"sent": sent})
            said.append(f"rule {b['rule']} {b['tom']}")
    rep["pinged_today"] = sent
    _write(report_path, rep)
    return "; ".join(said)


def show(rep):
    """The report in plain lines (rules.cmd and --preview)."""
    out = [f"Rule check at {rep['at'][:16].replace('T', ' ')}  (read-only, paper money)", ""]
    for who, t in rep["toms"].items():
        if "error" in t:
            out.append(f"{t['name']}: {t['error']}")
            continue
        bad = [r for r, c in t["checks"].items() if c["ok"] is False]
        unk = [r for r, c in t["checks"].items() if c["ok"] is None]
        ok = len(t["checks"]) - len(bad) - len(unk)
        out.append(f"{t['name']}: {ok} OK, {len(bad)} broken, {len(unk)} can't check   ({t['looks_today']} looks, {t['trades_today']} trades today)")
        for r in bad:
            out.append(f"   BROKEN  {LABELS[r]}: {t['checks'][r]['detail'][:300]}")
        if unk:
            out.append(f"   can't check: {', '.join(unk)}")
    return "\n".join(out)


def show_saved(path=None):
    """The last saved report, for the laptop (rules.cmd). Reads only."""
    try:
        rep = _load(path or REPORT)
    except (OSError, ValueError):
        return "No rule report yet: the checker writes one each minute on market days, 09:00-16:59."
    text = show(rep)
    age = datetime.now(IST) - (_ts(rep.get("at")) or datetime.now(IST))
    if age > timedelta(minutes=5):
        text += f"\n\n(this report is {int(age.total_seconds() // 60)} min old: the checker runs only on market days, 09:00-16:59)"
    if rep.get("pinged_today"):
        text += "\nPinged today: " + ", ".join(rep["pinged_today"])
    return text


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    if sys.argv[1:2] == ["--preview"]:              # a fresh check now (or at a time today), prints only, writes nothing
        when = datetime.fromisoformat(sys.argv[2]).replace(tzinfo=IST) if len(sys.argv) > 2 else None
        print(show(run(when)))
    else:                                           # the saved report
        print(show_saved())
