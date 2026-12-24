"""DAY REPLAY replayer (Akshar, 24 Dec 2026: "time machine"). Runs a recorded day again, fast, on any copy of TOM's code.

    python -m tom.replay run DAYFILE --code DIR [--code2 DIR2] [--out EMPTY_DIR]
    python -m tom.replay from-logs SAMPLE_DIR --day 2026-12-23 [--bv1 FILE]    # build a day file from old logs
    python tom/replay.py ...                                                   # the same, without importing tom

What it does: copies each code folder into a fresh temporary folder, builds a fresh copy of the start-of-day account
and state there, then feeds the recorded looks in order through that code's own ``TomEngine`` with a fake clock, a
fake price/news source and a fake Judge that only repeats the verdicts live TOM really got. It writes ``report.md``
and ``report.json``: every decision, the trades, cash, value after costs, and after selling costs and tax; with two
code folders, where their decisions differ and what that is worth.

Safety: the network is switched off inside the replay (no FYERS, no news, no Groq: a new debate the live day never
had counts as failed, and is listed). It refuses to write into ``tom_data``, ``tom_backups``, any live TOM home
(``~/tom``, ``~/tom_intraday``, ``~/tom_tv1``, ``~/tom_shadow``, ``~/tom_pings``) or a code folder it was given; the
output folder must be new or empty. Only one replay runs at a time, each code folder after the other (laptop heat).

Day file: written by ``tom/replay_recorder.py`` during a session, or by ``from-logs`` from the journal, the minds
book, the equity log, NSE's daily closes and a start-of-day backup. A log-built day is approximate; its own list
of what is missing goes into every report.
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__" and sys.path and os.path.realpath(sys.path[0] or ".") == os.path.dirname(os.path.realpath(__file__)):
    sys.path.pop(0)          # run as a script from tom/: its siblings must not shadow anything (the code under test comes later)

import argparse
import dataclasses
import gzip
import hashlib
import inspect
import json
import shutil
import subprocess
import tempfile
import zlib
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
LIVE_HOMES = ("tom", "tom_intraday", "tom_tv1", "tom_shadow", "tom_pings", "tom_backups", "tom_us", "tom_world")
FORBIDDEN_PARTS = ("tom_data", "tom_backups")
ANCHORS = ("NIFTYBEES", "MON100")
HIST_DAYS = 62                 # TOM's daily history is a 3-month chart: about 62 sessions
CODE_JSON_MAX = 2 * 1024 * 1024
REASON_CHARS = 240


# ── reading a day file ──────────────────────────────────────────────────────────────────────────────

def read_rows(path: str) -> tuple[list[dict], int]:
    """All rows of a day file (.jsonl.gz with many gzip blocks, or plain .jsonl) and how many lines were damaged."""
    with open(path, "rb") as fh:
        data = fh.read()
    bad_blocks = 0
    if path.endswith(".gz"):
        parts, pos = [], 0
        while pos < len(data):
            d = zlib.decompressobj(wbits=31)
            try:
                out = d.decompress(data[pos:])
                ok = d.eof
            except zlib.error:
                out, ok = b"", False
            if out and not ok:
                parts.append(out + b"\n")  # what a cut-off block still gives; its broken last line is counted as damaged
            if ok:
                parts.append(out)
                pos = len(data) - len(d.unused_data)
                continue
            # REVIEW 24 Dec: a block cut off by a crash or a full disk. Skip to the next block's gzip header,
            # so the looks written after it (the recorder keeps appending) are not lost.
            bad_blocks += 1
            nxt = data.find(b"\x1f\x8b\x08", pos + 1)
            if nxt < 0:
                break
            pos = nxt
        text = b"".join(parts).decode("utf-8", errors="replace")
    else:
        text = data.decode("utf-8", errors="replace")
    rows, bad = [], bad_blocks
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            bad += 1
    return rows, bad


def load_day(path: str) -> dict:
    """The day file as lookup tables: start files, looks in order, snapshots, prices, debates, minds, live reports."""
    rows, bad = read_rows(path)
    day = {"path": os.path.basename(path), "damaged_lines": bad, "start": None, "restarts": 0, "looks": [],
           "snaps": {}, "hist": {}, "news": {}, "prices": {}, "closes": {}, "debates": {}, "minds": [],
           "reports": {}, "watch": [], "missing": [], "source": "recorder", "debater_on": False, "date": None,
           "engine": {}}
    seen_looks = set()
    for r in rows:
        k = r.get("k")
        if k == "start":
            if day["start"] is None:
                day["start"] = r
                day["source"] = r.get("source", "recorder")
                day["missing"] = list(r.get("missing") or [])
                day["debater_on"] = bool(r.get("debater_on", False))
                day["engine"] = dict(r.get("engine") or {})
            else:
                day["restarts"] += 1
        elif k == "look":
            if r["t"] not in seen_looks:
                seen_looks.add(r["t"])
                day["looks"].append(r)
        elif k == "snap":
            day["snaps"].setdefault((r["t"], r["sym"]), r)
        elif k == "hist":
            day["hist"][r["key"]] = r
        elif k == "news":
            day["news"][r["key"]] = r["item"]
        elif k == "price":
            day["prices"].setdefault((r["t"], r["sym"]), []).append(r.get("v"))
        elif k == "closes":
            day["closes"][(r["t"], r["sym"])] = r.get("rows") or []
        elif k == "debate":
            day["debates"].setdefault((r["t"], r["sym"]), r)
            day["debater_on"] = True
        elif k == "minds":
            day["minds"].append((r["t"], r["row"]))
        elif k == "report":
            day["reports"][r["t"]] = r
        elif k == "watch":
            day["watch"].append((r["t"], list(r.get("symbols") or []), r.get("date")))
    day["looks"].sort(key=lambda r: r["t"])
    if day["looks"]:
        day["date"] = day["looks"][0]["t"][:10]
    return day


# ── safety ──────────────────────────────────────────────────────────────────────────────────────────

def _inside(path: str, root: str) -> bool:
    path, root = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def assert_safe_out(path: str, code_dirs=()) -> str:
    """Refuse an output folder inside live TOM data, a backup, a live home or a given code folder; must be new or empty."""
    real = os.path.realpath(path)
    parts = [p.lower() for p in real.replace("\\", "/").split("/")]
    for bad in FORBIDDEN_PARTS:
        if bad in parts:
            raise PermissionError(f"REFUSED: {real} is inside a '{bad}' folder (live data or backups)")
    home = os.path.expanduser("~")
    for name in LIVE_HOMES:
        if _inside(real, os.path.join(home, name)):
            raise PermissionError(f"REFUSED: {real} is inside the live folder ~/{name}")
    for code in code_dirs:
        if code and _inside(real, code):
            raise PermissionError(f"REFUSED: {real} is inside a code folder being replayed ({code})")
    if os.path.exists(real) and (not os.path.isdir(real) or os.listdir(real)):
        raise PermissionError(f"REFUSED: {real} already exists and is not an empty folder")
    return real


def copy_code(src: str, dest: str) -> None:
    """Copy one TOM code folder (tom/ and the small root modules it imports) into the temporary folder."""
    src = os.path.realpath(src)
    if not os.path.isfile(os.path.join(src, "tom", "engine.py")):
        raise FileNotFoundError(f"{src} has no tom/engine.py")
    if not os.path.isfile(os.path.join(src, "virtual_trading.py")):
        raise FileNotFoundError(f"{src} has no virtual_trading.py next to tom/ (copy the root modules too)")
    os.makedirs(dest)
    shutil.copytree(os.path.join(src, "tom"), os.path.join(dest, "tom"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak*", "mind_runners", "docs"))
    for name in sorted(os.listdir(src)):
        p = os.path.join(src, name)
        if os.path.isfile(p) and (name.endswith(".py") or (name.endswith(".json") and os.path.getsize(p) <= CODE_JSON_MAX)):
            shutil.copy2(p, os.path.join(dest, name))


def _sha(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:8]
    except OSError:
        return "?"


# ── the parent: copy, run each code in its own process, compare ─────────────────────────────────────

def run(day_path: str, codes: list[tuple[str, str]], out: str | None = None, include_closed: bool = False) -> dict:
    """Replay one day on one or two code folders; returns the report (also written as report.md / report.json)."""
    day_path = os.path.realpath(day_path)
    code_dirs = [os.path.realpath(c) for _l, c in codes]
    if out is None:
        out = tempfile.mkdtemp(prefix="tom_replay_")
    out = assert_safe_out(out, code_dirs)
    os.makedirs(out, exist_ok=True)
    results = []
    for (label, code), real_code in zip(codes, code_dirs):
        work = os.path.join(out, label)
        copy_code(real_code, os.path.join(work, "code"))
        result_path = os.path.join(work, "result.json")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "GROQ_API_KEY")}
        env.update(PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1", TOM_REPLAY_RECORD="0", PYTHONIOENCODING="utf-8")
        cmd = [sys.executable, "-E", "-B", os.path.abspath(__file__), "worker", day_path, os.path.join(work, "code"),
               os.path.join(work, "data"), result_path] + (["--closed"] if include_closed else [])
        proc = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        with open(os.path.join(work, "worker.log"), "w", encoding="utf-8") as fh:
            fh.write(proc.stdout + "\n--- stderr ---\n" + proc.stderr)
        if proc.returncode != 0 or not os.path.exists(result_path):
            raise RuntimeError(f"replay of {label} failed (exit {proc.returncode}); see {work}/worker.log\n"
                               + proc.stderr[-1500:])
        with open(result_path, encoding="utf-8") as fh:
            res = json.load(fh)
        res["label"] = label
        res["engine_sha"] = _sha(os.path.join(real_code, "tom", "engine.py"))
        results.append(res)
    report = build_report(results)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(render_report(report))
    report["out"] = out
    return report


def _compare(a: list[dict], b: list[dict]) -> dict:
    """Decision-by-decision comparison of two lists of {t, sym, action, qty, ...}."""
    ka = {(d["t"], d["sym"]): d for d in a}
    kb = {(d["t"], d["sym"]): d for d in b}
    both = sorted(set(ka) & set(kb))
    diff = []
    for key in both:
        x, y = ka[key], kb[key]
        if x["action"] != y["action"] or int(x.get("qty") or 0) != int(y.get("qty") or 0):
            diff.append({"t": key[0], "sym": key[1], "a": f"{x['action']} {int(x.get('qty') or 0)} ({x.get('path')})",
                         "b": f"{y['action']} {int(y.get('qty') or 0)} ({y.get('path')})",
                         "b_reason": str(y.get("reason", ""))[:160]})
    same_action = sum(1 for k in both if ka[k]["action"] == kb[k]["action"])
    return {"compared": len(both), "same_action": same_action, "differ": len(diff), "rows": diff,
            "only_a": len(set(ka) - set(kb)), "only_b": len(set(kb) - set(ka))}


def build_report(results: list[dict]) -> dict:
    """The day's report: each code's money and trades, how close it is to live, and A vs B."""
    rep = {"day": results[0]["day"], "source": results[0]["source"], "missing": results[0]["missing"], "codes": []}
    for res in results:
        live = res.get("live_decisions") or []
        entry = {k: res[k] for k in ("label", "engine_sha", "looks", "decisions_by_action", "trades", "money",
                                     "unknown_debates", "changed_debate_questions", "missing_snapshots",
                                     "missing_prices", "errors_sample", "debates_used")}
        entry["vs_live"] = _compare(live, res["decisions"]) if live else None
        entry["live_trades"] = [d for d in live if int(d.get("qty") or 0)]
        rep["codes"].append(entry)
    if len(results) == 2:
        a, b = results
        cmp = _compare(a["decisions"], b["decisions"])
        ma, mb = a["money"]["end"], b["money"]["end"]
        cmp["money_effect"] = {k: round(mb[k] - ma[k], 2) for k in ("value_on_screen", "after_sale_costs_and_tax", "cash")
                               if ma.get(k) is not None and mb.get(k) is not None}
        rep["a_vs_b"] = cmp
    return rep


def _rs(x) -> str:
    return "-" if x is None else f"Rs {x:,.2f}"


def render_report(rep: dict) -> str:
    """report.md in plain words."""
    L = [f"# Day replay: {rep['day']}  (built from: {rep['source']})", "",
         "Virtual money only. A replay repeats what TOM was given that day; it is not a forecast.", ""]
    if rep["missing"]:
        L += ["## What this day file does not have", ""] + [f"- {m}" for m in rep["missing"]] + [""]
    for c in rep["codes"]:
        m = c["money"]
        L += [f"## Code {c['label']} (engine {c['engine_sha']})", "",
              f"- Looks replayed: {c['looks']}. Decisions: " + ", ".join(f"{k} {v}" for k, v in sorted(c["decisions_by_action"].items())),
              f"- Debates used (repeated from the live day): {c['debates_used']}. New debates the live day never had "
              f"(counted as failed, so no buy): {len(c['unknown_debates'])}"
              + (f" ({', '.join(c['unknown_debates'][:12])})" if c["unknown_debates"] else ""),
              f"- Debates whose question changed (lens views differ from live, verdict reused anyway): {len(c['changed_debate_questions'])}",
              f"- Stocks the code asked for but the day file has no snapshot: {c['missing_snapshots']}; prices filled in: {c['missing_prices']}",
              "", "| | Start of day (first look prices) | End of day (last look prices) |", "|---|---|---|",
              f"| Cash | {_rs(m['start']['cash'])} | {_rs(m['end']['cash'])} |",
              f"| Value on screen (buying costs paid, before selling costs and tax) | {_rs(m['start']['value_on_screen'])} | {_rs(m['end']['value_on_screen'])} |",
              f"| If all sold: after selling costs and tax | {_rs(m['start']['after_sale_costs_and_tax'])} | {_rs(m['end']['after_sale_costs_and_tax'])} |",
              "", f"Costs paid today: {_rs(m['costs_today'])}. Change today after selling costs and tax: {_rs(m['day_change_after_tax'])}. "
              "Dividends: none counted (a one-day replay does not check ex-dates).", ""]
        if c["trades"]:
            L += ["| Time | Trade | Shares | Price | Costs | Why (path) |", "|---|---|---|---|---|---|"]
            L += [f"| {t['t'][11:16]} | {t['type']} {t['sym']} | {t['qty']:g} | {t['price']:.2f} | {t['costs']:.2f} | {t['path']} |" for t in c["trades"]]
        else:
            L += ["No trades."]
        L.append("")
        v = c.get("vs_live")
        if v:
            pct = 100.0 * v["same_action"] / v["compared"] if v["compared"] else 0.0
            L += [f"**Against what live TOM did:** {v['same_action']} of {v['compared']} decisions have the same action ({pct:.1f}%); "
                  f"{v['differ']} differ in action or shares. Live trades: "
                  + (", ".join(f"{d['t'][11:16]} {d['action']} {d['qty']} {d['sym']}" for d in c["live_trades"]) or "none") + ".", ""]
            if v["rows"]:
                L += ["| Time | Stock | Live | Replay | Replay's reason |", "|---|---|---|---|---|"]
                L += [f"| {r['t'][11:16]} | {r['sym']} | {r['a']} | {r['b']} | {r['b_reason']} |" for r in v["rows"][:40]]
                L.append("")
    if "a_vs_b" in rep:
        d = rep["a_vs_b"]
        a, b = rep["codes"][0]["label"], rep["codes"][1]["label"]
        L += [f"## {a} against {b}", "",
              f"{d['compared']} decisions compared; {d['differ']} differ (action or shares). "
              f"Only in {a}: {d['only_a']}; only in {b}: {d['only_b']}.", ""]
        eff = d.get("money_effect") or {}
        L += [f"Money effect at the day's last prices ({b} minus {a}): value on screen {_rs(eff.get('value_on_screen'))}, "
              f"after selling costs and tax {_rs(eff.get('after_sale_costs_and_tax'))}, cash {_rs(eff.get('cash'))}.", ""]
        if d["rows"]:
            L += [f"| Time | Stock | {a} | {b} | {b}'s reason |", "|---|---|---|---|---|"]
            L += [f"| {r['t'][11:16]} | {r['sym']} | {r['a']} | {r['b']} | {r['b_reason']} |" for r in d["rows"][:60]]
            L.append("")
    return "\n".join(L) + "\n"


# ── building a day file from old logs (for days before the recorder) ────────────────────────────────

def _gz_or_plain_lines(path: str):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _find(folder: str, *names: str):
    for n in names:
        p = os.path.join(folder, n)
        if os.path.exists(p):
            return p
    return None


def from_logs(sample: str, day: str, out_path: str, bv1: str | None = None, hist_days: int = HIST_DAYS) -> dict:
    """Build a day file from the journal, minds book, equity log, NSE closes and a start backup. Returns a summary."""
    sample = os.path.realpath(sample)
    assert_safe_file(out_path)
    jpath = _find(sample, f"journal_{day}.jsonl.gz", f"journal_{day}.jsonl")
    if not jpath:
        raise FileNotFoundError(f"no journal_{day}.jsonl(.gz) in {sample}")
    journal = [r for r in _gz_or_plain_lines(jpath) if str(r.get("decided_at", ""))[:10] == day]
    start_dir = os.path.join(sample, "start")
    missing = [
        "Built from logs, not recorded: the journal keeps one row per stock per look (price, previous close, NIFTY, news), "
        "so stocks TOM skipped that look (no price, history gap, frozen) have no snapshot, and new code can't decide on them.",
        f"Daily history comes from NSE's daily closes (last {hist_days} sessions before the day), not the Yahoo chart TOM read: small differences are possible.",
        "News scores are the journal's (rounded to 3 decimals); how many headlines were merged into each event is not kept (set to 1).",
        "Start-of-day files come from the evening backup of the day before: changes made at the 09:14 closed look "
        "(case grading, calibration, BV1 learning) are missing.",
    ]
    files = {}
    names = {"state.json": "state.json", "virtual_trading.json": "users/tom/virtual_trading.json", "settings.json": "settings.json",
             "cases.jsonl": "cases.jsonl", "calibration.json": "calibration.json", "falsifiers.jsonl": "falsifiers.jsonl",
             "postmortems.jsonl": "postmortems.jsonl", "coach_notepad.jsonl": "coach_notepad.jsonl",
             "coach_scorecard.jsonl": "coach_scorecard.jsonl", "equity.jsonl": "equity.jsonl"}
    for src, rel in names.items():
        p = os.path.join(start_dir, src)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                files[rel] = fh.read()
    if "users/tom/virtual_trading.json" not in files or "state.json" not in files:
        raise FileNotFoundError(f"{start_dir} needs state.json and virtual_trading.json")
    if bv1:
        with open(bv1, encoding="utf-8") as fh:
            files["bv1_brain.json"] = fh.read()
        brain_day = (json.loads(files["bv1_brain.json"]).get("learned_on") or "?")
        missing.append(f"BV1's brain is the copy given ({os.path.basename(bv1)}, learned on {brain_day}); "
                       + ("it may know results that came after this day." if brain_day > day else "it is from this day or before."))
    else:
        missing.append("No BV1 brain given: BV1 starts blank in the replay (live BV1 had lessons).")
    account = json.loads(files["users/tom/virtual_trading.json"])

    # daily history
    cpath = _find(sample, "closes_nse_bhavcopy.json.gz", "closes_nse_bhavcopy.json")
    closes = {}
    if cpath:
        opener = gzip.open if cpath.endswith(".gz") else open
        with opener(cpath, "rt", encoding="utf-8") as fh:
            closes = json.load(fh).get("closes", {})
    hist_rows, hist_key = [], {}
    for sym, by_day in sorted(closes.items()):
        prior = sorted((d, c) for d, c in by_day.items() if d < day)[-hist_days:]
        h = {"dates": [d for d, _c in prior], "closes": [float(c) for _d, c in prior]}
        k = hashlib.sha1(json.dumps(h, sort_keys=True).encode()).hexdigest()[:16]
        hist_key[sym] = k
        hist_rows.append({"k": "hist", "key": k, **h})
    if not closes:
        missing.append("No daily closes file: every snapshot has an empty history (the lenses will see no trend).")

    # equity: the core fund's price at each look, and TOM's value (to work out MON100, which no log keeps)
    equity = {}
    epath = _find(sample, f"equity_{day}.jsonl")
    if epath:
        for r in _gz_or_plain_lines(epath):
            equity[str(r.get("at", ""))[:19]] = r

    by_look: dict[str, list[dict]] = {}
    for r in journal:
        by_look.setdefault(r["decided_at"], []).append(r)
    looks = sorted(by_look)
    rows = []
    news_seen = {}
    cash = float(account.get("cash", 0.0))
    held = {s: float(h.get("quantity", 0.0)) for s, h in account.get("holdings", {}).items()}
    mon_last = float((account.get("holdings", {}).get("MON100") or {}).get("average_cost") or 0.0) or None
    mon_estimated = mon_failed = 0
    for t in looks:
        rows.append({"k": "look", "t": t, "open": True})
        look_prices = {}
        for r in by_look[t]:
            sym, snap = r["symbol"], r.get("snapshot") or {}
            if (t, sym) in look_prices:
                continue
            look_prices[(t, sym)] = float(r["price"])
            keys = []
            for n in snap.get("news") or []:
                item = {"title": n.get("title", ""), "sentiment": n.get("sentiment", 0.0), "relevance": n.get("relevance", 0.0),
                        "published_at": n.get("published_at"), "scored_by": n.get("scored_by", "keywords"),
                        "model_scores": sorted([k, v] for k, v in (n.get("model_scores") or {}).items()),
                        "agreement": n.get("agreement", 1.0), "story_count": 1, "rating_override": n.get("rating_override")}
                k = hashlib.sha1(json.dumps(item, sort_keys=True).encode()).hexdigest()[:16]
                if k not in news_seen:
                    news_seen[k] = True
                    rows.append({"k": "news", "key": k, "item": item})
                keys.append(k)
            rows.append({"k": "snap", "t": t, "sym": sym, "symbol": sym, "taken_at": t, "price": float(r["price"]),
                         "previous_close": float(snap.get("previous_close") or r["price"]),
                         "market_change_pct": float(snap.get("market_change_pct") or 0.0),
                         "market_known": bool(snap.get("market_known", True)),
                         "news_available": bool(snap.get("news_available", True)), "news_error": snap.get("news_error", ""),
                         "news": keys, "hist": hist_key.get(sym)})
            if r.get("debate"):
                lens = [[(r.get(x) or {}).get("action"), round(float((r.get(x) or {}).get("score") or 0.0), 3)]
                        if r.get(x) else None for x in ("classical", "behavioural")]
                rows.append({"k": "debate", "t": t, "sym": sym, "lens": lens, "result": r["debate"]})
        # the account after this look's trades, then MON100's price from the value TOM logged
        for r in by_look[t]:
            ex = r.get("execution")
            if ex and ex.get("quantity"):
                act = (r.get("decision") or {}).get("action")
                q, p, c = float(ex["quantity"]), float(ex["price"]), float(ex.get("costs") or 0.0)
                if act == "BUY":
                    cash -= q * p + c
                    held[r["symbol"]] = held.get(r["symbol"], 0.0) + q
                elif act == "SELL":
                    cash += q * p - c
                    held[r["symbol"]] = held.get(r["symbol"], 0.0) - q
                if r["symbol"] == "MON100":
                    mon_last = p
        eq = equity.get(t[:19])
        core = float(eq["benchmark"]) if eq and eq.get("benchmark") else None
        if core:
            rows.append({"k": "price", "t": t, "sym": "NIFTYBEES", "v": core})
        if eq and core and held.get("MON100", 0) > 0:
            others, ok = 0.0, True
            for s, q in held.items():
                if q <= 0 or s == "MON100":
                    continue
                p = core if s == "NIFTYBEES" else look_prices.get((t, s))
                if p is None:
                    ok = False
                    break
                others += q * p
            est = (float(eq["value"]) - cash - others) / held["MON100"] if ok else None
            if est and mon_last and 0.85 <= est / mon_last <= 1.15:
                mon_last = est
                mon_estimated += 1
            else:
                mon_failed += 1
        if mon_last and held.get("MON100", 0) > 0:
            rows.append({"k": "price", "t": t, "sym": "MON100", "v": round(mon_last, 2)})
        for s, q in held.items():                       # held stocks: the value check asks for their price too
            if q > 0 and (t, s) in look_prices:
                rows.append({"k": "price", "t": t, "sym": s, "v": look_prices[(t, s)]})
        rows.append({"k": "report", "t": t, "open": True, "debates": sum(1 for r in by_look[t] if r.get("debate")),
                     "decisions": [{"sym": r["symbol"], "action": (r.get("decision") or {}).get("action"),
                                    "path": (r.get("decision") or {}).get("path"),
                                    "conf": round(float((r.get("decision") or {}).get("confidence") or 0.0), 4),
                                    "qty": int((r.get("execution") or {}).get("quantity") or 0), "price": r.get("price"),
                                    "debated": bool(r.get("debate")),
                                    "reason": str((r.get("decision") or {}).get("reason", ""))[:REASON_CHARS],
                                    "guard": str((r.get("guard") or {}).get("reason", ""))[:REASON_CHARS]} for r in by_look[t]]})
    missing.append(f"MON100's price is not in any log: worked out from TOM's logged value at {mon_estimated} looks"
                   + (f", carried from the look before at {mon_failed}" if mon_failed else "") + " (a small error moves only MON100's value).")

    # Minds opinions: visible from the moment they were made
    mpath = _find(sample, f"minds_{day}.jsonl.gz", f"minds_{day}.jsonl")
    minds = [r for r in _gz_or_plain_lines(mpath)] if mpath else []
    for r in sorted(minds, key=lambda r: r.get("decided_at", "")):
        rows.append({"k": "minds", "t": r.get("decided_at"), "row": r})
    if not minds:
        missing.append("No Minds file: the Minds have no vote in the replay.")

    # the day's watchlist (the morning filter's list), from the evening state of that day
    watch, wdate = None, None
    spath = _find(sample, f"end_state_{day}_1615.json", f"end_state_{day}.json")
    if spath:
        with open(spath, encoding="utf-8") as fh:
            w = json.load(fh).get("watchlist") or {}
        if w.get("date") == day:
            watch, wdate = list(w.get("symbols") or []), day
    if watch is None:
        watch = sorted({r["symbol"] for r in journal} - set(account.get("holdings", {})))
        missing.append("The day's watchlist was rebuilt from the journal (stocks seen minus stocks held at the start).")

    debater_on = any(r.get("debate") for r in journal)
    rpath = _find(sample, f"runner_{day}.log")
    if rpath:
        with open(rpath, encoding="utf-8", errors="replace") as fh:
            debater_on = debater_on or "debate: on" in fh.read()
    head = {"k": "start", "t": looks[0] if looks else f"{day}T09:15:00+05:30", "format": 1, "restart": False,
            "files": files, "code": {}, "source": "logs", "missing": missing, "debater_on": debater_on}
    watch_row = {"k": "watch", "t": head["t"], "date": wdate, "symbols": watch}
    with gzip.open(out_path, "wt", encoding="utf-8") as fh:
        for r in [head, watch_row] + hist_rows + rows:
            fh.write(json.dumps(r, separators=(",", ":"), sort_keys=True) + "\n")
    return {"day": day, "looks": len(looks), "journal_rows": len(journal), "minds": len(minds), "out": out_path,
            "bytes": os.path.getsize(out_path), "missing": missing}


def assert_safe_file(path: str) -> None:
    """A day file built from logs may not land in live data, backups or a live home."""
    folder = os.path.dirname(os.path.realpath(path)) or "."
    parts = [p.lower() for p in folder.replace("\\", "/").split("/")]
    for bad in FORBIDDEN_PARTS:
        if bad in parts:
            raise PermissionError(f"REFUSED: {path} is inside a '{bad}' folder")
    home = os.path.expanduser("~")
    for name in LIVE_HOMES:
        if _inside(folder, os.path.join(home, name)):
            raise PermissionError(f"REFUSED: {path} is inside the live folder ~/{name}")
    if os.path.exists(path):
        raise PermissionError(f"REFUSED: {path} already exists")


# ── the worker: one code folder, in its own process, network off ────────────────────────────────────

class _Clock:
    t: datetime = datetime(2000, 1, 1, tzinfo=IST)

    def now(self) -> datetime:
        return self.t


def _block_network() -> None:
    import socket

    def blocked(*_a, **_k):
        raise OSError("replay: the network is switched off")
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked


def _parse_dt(text):
    if not text:
        return None
    try:
        d = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=IST)
    except ValueError:
        return None


class ReplayMarket:
    """Answers the engine's market questions from the day file, for the look being replayed."""

    def __init__(self, day, snapshot_cls, news_cls):
        self.day, self.look = day, None
        self.snap_fields = {f.name for f in dataclasses.fields(snapshot_cls)}
        self.news_fields = {f.name for f in dataclasses.fields(news_cls)}
        self.snapshot_cls, self.news_cls = snapshot_cls, news_cls
        self.calls: dict = {}
        self.missing_snaps: set = set()
        self.missing_prices = 0
        self.open = False
        self._built: dict = {}

    def is_open(self, now):
        """Whether the look being replayed was an open-market look."""
        return self.open

    def _news(self, key):
        item = self.day["news"].get(key)
        if item is None:
            return None
        kw = {}
        for name, v in item.items():
            if name not in self.news_fields:
                continue
            if name == "published_at":
                v = _parse_dt(v)
            elif name == "model_scores":
                v = tuple((str(a), float(b)) for a, b in (v or []))
            kw[name] = v
        return self.news_cls(**kw)

    def snapshot(self, symbol, now):
        """The recorded snapshot of this stock at this look, rebuilt with this code's own classes (None if not recorded)."""
        key = (self.look, symbol)
        if key in self._built:
            return self._built[key]
        row = self.day["snaps"].get(key)
        if row is None:
            self.missing_snaps.add(key)
            return None
        if row.get("none"):
            return None
        hist = self.day["hist"].get(row.get("hist")) or {"dates": [], "closes": []}
        kw = {"prior_closes": tuple(float(c) for c in hist["closes"]),
              "prior_dates": tuple(date.fromisoformat(d) for d in hist["dates"]),
              "news": tuple(n for n in (self._news(k) for k in row.get("news") or []) if n is not None)}
        for name in ("symbol", "price", "previous_close", "market_change_pct", "news_available", "news_error", "market_known"):
            if name in row:
                kw[name] = row[name]
        kw["taken_at"] = _parse_dt(row.get("taken_at")) or now
        snap = self.snapshot_cls(**{k: v for k, v in kw.items() if k in self.snap_fields})
        self._built[key] = snap
        return snap

    def price(self, symbol):
        """The recorded price answer (in call order); else this look's snapshot price, else the latest earlier one."""
        key = (self.look, symbol)
        vals = self.day["prices"].get(key)
        if vals:
            i = self.calls.get(key, 0)
            self.calls[key] = i + 1
            return vals[min(i, len(vals) - 1)]
        snap = self.snapshot(symbol, None) if (self.look, symbol) in self.day["snaps"] else None
        self.missing_prices += 1
        if snap is not None:
            return snap.price
        for (t, s), v in sorted(self.day["prices"].items(), reverse=True):      # the latest earlier answer
            if s == symbol and t <= self.look and v and v[-1]:
                return v[-1]
        return None

    def daily_closes(self, symbol):
        """Recorded daily closes for this look, else the history inside the stock's latest snapshot."""
        rows = self.day["closes"].get((self.look, symbol))
        if rows is not None:
            return [(date.fromisoformat(d), float(c)) for d, c in rows]
        for (t, s), row in sorted(self.day["snaps"].items(), reverse=True):
            if s == symbol and t <= (self.look or "~") and row.get("hist") in self.day["hist"]:
                h = self.day["hist"][row["hist"]]
                return [(date.fromisoformat(d), float(c)) for d, c in zip(h["dates"], h["closes"])]
        return []


class ReplayDebater:
    """Repeats the Judge's real verdicts from the live day. A debate live TOM never had raises (= failed, no buy)."""

    def __init__(self, day, result_cls, action_cls, lens_print):
        self.day, self.look = day, None
        self.result_cls, self.action_cls, self.lens_print = result_cls, action_cls, lens_print
        self.unknown: list = []
        self.changed: list = []
        self.used = 0

    def run(self, snapshot, classical, behavioural, rule):
        """The live day's verdict for this stock at this look; raises if there was none (the engine treats it as failed)."""
        key = (self.look, snapshot.symbol)
        row = self.day["debates"].get(key)
        tag = f"{self.look[11:16]} {snapshot.symbol}"
        if row is None:
            self.unknown.append(tag)
            raise RuntimeError("replay: live TOM had no debate on this stock at this look, so there is no verdict to repeat")
        if row.get("result") is None:
            raise RuntimeError(row.get("error") or "debate failed on the live day")
        if row.get("lens") and row["lens"] != [self.lens_print(classical), self.lens_print(behavioural)]:
            self.changed.append(tag)
        r = row["result"]
        self.used += 1
        fields = {f.name for f in dataclasses.fields(self.result_cls)}
        kw = {"action": self.action_cls(r.get("action", "HOLD")), "confidence": float(r.get("confidence") or 0.0),
              "reason": r.get("reason", ""), "bull": r.get("bull", ""), "bear": r.get("bear", "")}
        return self.result_cls(**{k: v for k, v in kw.items() if k in fields})


def _lens_print(view):
    if view is None:
        return None
    return [getattr(getattr(view, "action", None), "value", str(getattr(view, "action", ""))),
            round(float(getattr(view, "score", 0.0)), 3)]


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _money(account: dict, prices: dict, today: date, tax_mod) -> dict:
    cash = float(account.get("cash", 0.0))
    value = cash + sum(float(h.get("quantity", 0.0)) * float(prices.get(s) or h.get("average_cost", 0.0))
                       for s, h in account.get("holdings", {}).items() if float(h.get("quantity", 0.0)) > 0)
    after = None
    if tax_mod is not None:
        try:
            after = tax_mod.estimate(account, prices, today)["after_tax"]
        except Exception:                                   # noqa: BLE001 - an estimate must never stop the replay
            after = None
    return {"cash": round(cash, 2), "value_on_screen": round(value, 2), "after_sale_costs_and_tax": after}


def worker(day_path: str, code_dir: str, data_dir: str, result_path: str, include_closed: bool = False) -> None:
    """Replay the day on one code folder (already copied into the temporary folder). Writes result.json."""
    _block_network()
    work = os.path.dirname(os.path.realpath(data_dir))
    if not _inside(code_dir, work) or not _inside(result_path, work):
        raise PermissionError("REFUSED: the worker only writes inside its own temporary folder")
    assert_safe_out(data_dir)
    sys.path.insert(0, os.path.realpath(code_dir))
    clock = _Clock()

    import virtual_trading

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.t.astimezone(tz) if tz else clock.t.replace(tzinfo=None)
    virtual_trading.datetime = _FakeDatetime            # transaction times follow the replayed clock

    import tom.engine as E
    from tom.models import Action, MarketSnapshot, NewsItem
    from tom.debate import DebateResult
    from tom.settings import FdPlan
    try:
        from tom import tax as tax_mod
    except Exception:                                     # noqa: BLE001 - older code without tom/tax.py
        tax_mod = None
    E.DEFAULT_DATA_DIR = data_dir

    day = load_day(day_path)
    if day["start"] is None:
        raise ValueError("the day file has no start row (start-of-day account and state)")
    for rel, text in day["start"]["files"].items():
        if ".." in rel.replace("\\", "/").split("/"):
            raise PermissionError(f"REFUSED: odd start file name {rel}")
        _write(os.path.join(data_dir, *rel.split("/")), text)

    market = ReplayMarket(day, MarketSnapshot, NewsItem)
    debater = ReplayDebater(day, DebateResult, Action, _lens_print) if day["debater_on"] else None
    cfg = day["engine"]
    if "fd" not in cfg:
        fd = FdPlan()                                     # the live session's default (a log-built day)
    elif cfg["fd"] is None:
        fd = None
    else:
        names = {f.name for f in dataclasses.fields(FdPlan)}
        fd = FdPlan(**{k: v for k, v in cfg["fd"].items() if k in names})
    wanted = dict(data_dir=data_dir, clock=clock.now, debater=debater, minds=None, universe_source=None,
                  history_feed=None, fd=fd, max_workers=1)
    if cfg.get("plan") is False:
        wanted["plan"] = None
    accepted = inspect.signature(E.TomEngine.__init__).parameters
    engine = E.TomEngine(market, **{k: v for k, v in wanted.items() if k in accepted})
    if not _inside(engine.data_dir, work):
        raise PermissionError("REFUSED: the engine's data folder is outside the temporary folder")

    state_path = os.path.join(data_dir, "state.json")
    minds_path = os.path.join(data_dir, "minds.jsonl")
    decisions, errors, live = [], [], []
    first_prices, last_prices = None, {}
    start_account = json.loads(day["start"]["files"].get("users/tom/virtual_trading.json") or "{}")
    tx_before = len(start_account.get("transactions", []))
    looks = 0
    for look in day["looks"]:
        if not look.get("open") and not include_closed:
            continue
        t = look["t"]
        clock.t = _parse_dt(t)
        market.look, market.open = t, bool(look.get("open"))
        market.calls = {}
        if debater is not None:
            debater.look = t
        # the inputs from outside TOM's own loop: today's Minds opinions seen so far, and the watchlist
        _write(minds_path, "".join(json.dumps(r) + "\n" for seen, r in day["minds"] if seen <= t))
        watch = [w for w in day["watch"] if w[0] <= t]
        if watch:
            try:
                with open(state_path, encoding="utf-8") as fh:
                    st = json.load(fh)
            except (OSError, ValueError):
                st = {}
            st["watchlist"] = {"date": watch[-1][2] or t[:10], "symbols": watch[-1][1]}
            _write(state_path, json.dumps(st, indent=2))
        report = engine.run_cycle()
        looks += 1
        prices = {s: r["price"] for (lt, s), r in day["snaps"].items() if lt == t and "price" in r}
        prices.update({s: v[-1] for (lt, s), v in day["prices"].items() if lt == t and v and v[-1]})
        last_prices.update(prices)
        if first_prices is None:
            first_prices = dict(prices)
        for d in report.decisions:
            decisions.append({"t": t, "sym": d["symbol"], "action": d["decision"], "path": d["path"],
                              "conf": round(float(d["confidence"]), 4), "qty": int(d["executed_quantity"] or 0),
                              "price": d["price"], "debated": bool(d.get("debated")),
                              "reason": str(d.get("reason", ""))[:REASON_CHARS], "guard": str(d.get("guard", ""))[:REASON_CHARS]})
        errors += [f"{t[11:16]} {e}"[:200] for e in report.errors]
        live += [{"t": t, **d} for d in (day["reports"].get(t) or {}).get("decisions", [])]

    account = engine.broker.load()
    today = date.fromisoformat(day["date"]) if day["date"] else date.today()
    trades, costs = [], 0.0
    by_key = {(d["t"][:16], d["sym"]): d for d in decisions if d["qty"]}
    for tx in account.get("transactions", [])[tx_before:]:
        if tx.get("type") not in ("BUY", "SELL"):
            continue
        c = float(tx.get("costs") or 0.0)
        costs += c
        ts = str(tx.get("timestamp", ""))
        d = by_key.get((ts[:16], tx.get("symbol"))) or {}
        trades.append({"t": ts, "type": tx["type"], "sym": tx.get("symbol"), "qty": float(tx.get("quantity", 0)),
                       "price": float(tx.get("price", 0.0)), "costs": round(c, 2), "path": d.get("path", "")})
    start_m = _money(start_account, first_prices or {}, today, tax_mod)
    end_m = _money(account, last_prices, today, tax_mod)
    by_action: dict = {}
    for d in decisions:
        by_action[d["action"]] = by_action.get(d["action"], 0) + 1
    result = {
        "day": day["date"], "source": day["source"], "missing": day["missing"] + (
            [f"{day['restarts']} session restart(s) that day: the first start-of-day copy is used"] if day["restarts"] else []) + (
            [f"{day['damaged_lines']} damaged line(s) skipped in the day file"] if day["damaged_lines"] else []),
        "looks": looks, "decisions": decisions, "decisions_by_action": by_action, "trades": trades,
        "money": {"start": start_m, "end": end_m, "costs_today": round(costs, 2),
                  "day_change_after_tax": (round(end_m["after_sale_costs_and_tax"] - start_m["after_sale_costs_and_tax"], 2)
                                           if end_m["after_sale_costs_and_tax"] is not None and start_m["after_sale_costs_and_tax"] is not None else None)},
        "unknown_debates": debater.unknown if debater else [], "changed_debate_questions": debater.changed if debater else [],
        "debates_used": debater.used if debater else 0,
        "missing_snapshots": len(market.missing_snaps), "missing_prices": market.missing_prices,
        "errors_sample": errors[:30], "live_decisions": live,
    }
    _write(result_path, json.dumps(result, indent=1, sort_keys=True))


# ── command line ────────────────────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    """Command line: run, from-logs, or the internal worker."""
    p = argparse.ArgumentParser(prog="python -m tom.replay", description="Replay a recorded TOM day on any code copy.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="replay a day file on one or two code folders")
    r.add_argument("day")
    r.add_argument("--code", required=True, help="code folder A (has tom/ and virtual_trading.py)")
    r.add_argument("--code2", help="code folder B, to compare with A")
    r.add_argument("--label", default="A")
    r.add_argument("--label2", default="B")
    r.add_argument("--out", help="new or empty folder for the report (default: a new temporary folder)")
    r.add_argument("--closed", action="store_true", help="also replay closed-market looks (grading, Coach): normally skipped")
    f = sub.add_parser("from-logs", help="build a day file from old logs (journal, minds, equity, closes, start backup)")
    f.add_argument("sample")
    f.add_argument("--day", required=True)
    f.add_argument("--bv1", help="a bv1_brain.json to start BV1 from (else BV1 starts blank)")
    f.add_argument("--out", help="where to write the day file (default: <sample>/day_<day>_from_logs.jsonl.gz)")
    f.add_argument("--hist-days", type=int, default=HIST_DAYS)
    w = sub.add_parser("worker")
    w.add_argument("day")
    w.add_argument("code")
    w.add_argument("data")
    w.add_argument("result")
    w.add_argument("--closed", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "worker":
        worker(a.day, a.code, a.data, a.result, a.closed)
        return 0
    if a.cmd == "from-logs":
        out = a.out or os.path.join(a.sample, f"day_{a.day}_from_logs.jsonl.gz")
        s = from_logs(a.sample, a.day, out, bv1=a.bv1, hist_days=a.hist_days)
        print(f"day file: {s['out']} ({s['bytes']:,} bytes, {s['looks']} looks, {s['journal_rows']} journal rows, {s['minds']} Minds rows)")
        for m in s["missing"]:
            print(f"  missing: {m}")
        return 0
    codes = [(a.label, a.code)] + ([(a.label2, a.code2)] if a.code2 else [])
    rep = run(a.day, codes, out=a.out, include_closed=a.closed)
    print(render_report(rep))
    print(f"report: {os.path.join(rep['out'], 'report.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
