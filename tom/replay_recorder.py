"""DAY REPLAY recorder (Akshar, 24 Dec 2026: "time machine"): writes down what TOM was given at every look.

It sits *around* the engine, never inside it. ``install(engine)`` wraps three doors the engine already uses:

* the market source (``is_open``, ``snapshot``, ``price``, ``daily_closes``): it keeps a copy of every answer;
* the debater (``run``): it keeps the Judge's verdict, or the error;
* the Minds book (``records``): it keeps today's Minds opinions the first time the engine reads them.

Nothing is asked twice and nothing new is asked: it only copies answers the engine already got, so it costs no
FYERS request and no news request. Every recorder step is wrapped: an error is logged once and swallowed, and the
real answer goes back to the engine unchanged. It can never stop or change a trade.

File: ``tom_data/replay/YYYY-MM-DD.jsonl.gz``, one gzip block per look (a crash loses at most the look in progress).
Rows (``k`` = kind): ``start`` (small TOM files at the first open look), ``look``, ``watch`` (the watchlist when it
changes), ``snap``, ``hist`` (daily history, stored once per change), ``news`` (each headline stored once), ``price``,
``closes``, ``debate``, ``minds``, ``report`` (what TOM decided that look). ``tom/replay.py`` reads it back.

On/off: on by default. ``TOM_REPLAY_RECORD=0`` in the environment, or a file ``tom_data/replay/OFF``, turns it off
(the file is checked at every look, so it can be switched off during a session without a restart).
"""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import logging
import os
import shutil
import threading
from datetime import date, datetime
from typing import Optional

log = logging.getLogger("tom")

RECORD_DEFAULT = True                     # on once installed; see the module docstring for the two off switches
ENV_FLAG = "TOM_REPLAY_RECORD"
DIR_NAME = "replay"
OFF_FILE = "OFF"
FORMAT = 1
MAX_DAY_BYTES = 40 * 1024 * 1024          # a day file never grows past this (a normal day is well under 1 MB)
MIN_FREE_BYTES = 300 * 1024 * 1024        # stop writing if the disk is nearly full
MAX_START_FILE_BYTES = 2 * 1024 * 1024    # big files (journal, universe) are not copied into the start row
START_FILES = ("state.json", "users/tom/virtual_trading.json", "settings.json", "bv1_brain.json", "cases.jsonl",
               "calibration.json", "falsifiers.jsonl", "postmortems.jsonl", "coach_notepad.jsonl",
               "coach_scorecard.jsonl", "equity.jsonl", "sectors.json", "rewards.json")
REASON_CHARS = 240


def recording_enabled(data_dir: str) -> bool:
    """True unless switched off by the environment flag or the OFF file."""
    flag = os.environ.get(ENV_FLAG, "").strip().lower()
    if flag in ("0", "off", "no", "false"):
        return False
    if flag not in ("1", "on", "yes", "true") and not RECORD_DEFAULT:
        return False
    return not os.path.exists(os.path.join(data_dir, DIR_NAME, OFF_FILE))


def _iso(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _key(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:16]


def news_row(item) -> dict:
    """One headline as plain JSON (every field the NewsItem class of this code has)."""
    out = {}
    for f in dataclasses.fields(item):
        v = getattr(item, f.name)
        if f.name == "model_scores":
            v = [list(p) for p in v]
        out[f.name] = _iso(v)
    return out


def lens_print(view) -> Optional[list]:
    """A short fingerprint of one lens view (action and score), to see later if a debate question was the same."""
    if view is None:
        return None
    return [getattr(getattr(view, "action", None), "value", str(getattr(view, "action", ""))),
            round(float(getattr(view, "score", 0.0)), 3)]


class DayRecorder:
    """Collects one look's rows in memory and appends them to today's file as one gzip block."""

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.dir = os.path.join(data_dir, DIR_NAME)
        self._lock = threading.Lock()
        self._buf: list[dict] = []
        self._look: Optional[str] = None
        self._day: Optional[str] = None
        self._in_look = False
        self._open = False
        self._started: set = set()
        self._seen_hist: set = set()
        self._seen_news: set = set()
        self._seen_minds: set = set()
        self._watch_key: Optional[str] = None
        self._warned: set = set()
        self._full: set = set()
        self.errors = 0
        self.on = True
        self.config: dict = {}             # how the session built its engine (FD on or off, debater on or off)

    # -- safety ---------------------------------------------------------------------------------------
    def _fail(self, where: str, exc: BaseException) -> None:
        self.errors += 1
        if where not in self._warned:              # one log line per kind of failure, never a flood
            self._warned.add(where)
            log.warning("replay recorder: %s failed, skipped (%s); trading is not affected", where, str(exc)[:200])

    def _add(self, row: dict) -> None:
        with self._lock:
            self._buf.append(row)

    # -- look boundaries ------------------------------------------------------------------------------
    def begin_look(self, now: datetime, is_open, error: str = "") -> None:
        """A new look starts (the engine just asked if the market is open)."""
        try:
            self.flush()
            self._in_look = False
            self.on = recording_enabled(self.data_dir)
            if not self.on:
                return
            self._look, self._day, self._in_look = now.isoformat(), now.date().isoformat(), True
            self._open = bool(is_open)
            row = {"k": "look", "t": self._look, "open": None if is_open is None else bool(is_open)}
            if error:
                row["error"] = error[:300]
            self._add(row)
            if is_open:
                if self._day not in self._started:
                    self._start_row(now)
                self._watch_row()
        except Exception as exc:                   # noqa: BLE001 - the recorder never raises
            self._fail("begin_look", exc)

    def end_look(self, report=None) -> None:
        """The look is over: add what TOM decided and write the block."""
        try:
            if self._in_look and self.on and report is not None and self._look:
                self._add(self._report_row(report))
        except Exception as exc:                   # noqa: BLE001
            self._fail("end_look", exc)
        self._in_look = False
        self.flush()

    def flush(self) -> None:
        """Append the rows collected so far to today's file as one gzip block."""
        try:
            with self._lock:
                rows, self._buf = self._buf, []
            if not rows or not self._day:
                return
            if self._day in self._full:
                return
            os.makedirs(self.dir, exist_ok=True)
            path = os.path.join(self.dir, f"{self._day}.jsonl.gz")
            size = os.path.getsize(path) if os.path.exists(path) else 0
            if size > MAX_DAY_BYTES or shutil.disk_usage(self.dir).free < MIN_FREE_BYTES:
                self._full.add(self._day)
                log.warning("replay recorder: day file too big or disk nearly full, recording stopped for %s", self._day)
                return
            text = "".join(json.dumps(r, separators=(",", ":"), default=str) + "\n" for r in rows)
            with open(path, "ab") as fh:
                fh.write(gzip.compress(text.encode("utf-8"), compresslevel=6))
        except Exception as exc:                   # noqa: BLE001
            self._fail("flush", exc)

    # -- rows -----------------------------------------------------------------------------------------
    def _read_text(self, rel: str) -> Optional[str]:
        path = os.path.join(self.data_dir, *rel.split("/"))
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_START_FILE_BYTES:
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()

    def _start_row(self, now: datetime) -> None:
        path = os.path.join(self.dir, f"{self._day}.jsonl.gz")
        restart = os.path.exists(path) and os.path.getsize(path) > 0
        files = {}
        for rel in START_FILES:
            try:
                text = self._read_text(rel)
            except Exception as exc:               # noqa: BLE001
                self._fail("start file " + rel, exc)
                continue
            if text is not None:
                files[rel] = text
        code = {}
        here = os.path.dirname(os.path.abspath(__file__))
        for name in ("engine.py", "data.py", "models.py", "bv1.py", "agent.py", "lenses.py", "risk_guard.py"):
            try:
                with open(os.path.join(here, name), "rb") as fh:
                    code[name] = hashlib.sha256(fh.read()).hexdigest()[:16]
            except OSError:
                pass
        self._add({"k": "start", "t": now.isoformat(), "format": FORMAT, "restart": restart, "files": files,
                   "code": code, "source": "recorder", "engine": self.config,
                   "debater_on": bool(self.config.get("debater"))})
        self._started.add(self._day)

    def _watch_row(self) -> None:
        try:
            text = self._read_text("state.json")
            watch = ((json.loads(text) if text else {}).get("watchlist") or {}) if text else {}
        except Exception as exc:                   # noqa: BLE001
            self._fail("watchlist", exc)
            return
        key = _key(watch)
        if key != self._watch_key:
            self._watch_key = key
            self._add({"k": "watch", "t": self._look, "date": watch.get("date"), "symbols": list(watch.get("symbols") or [])})

    def on_snapshot(self, symbol: str, now: datetime, snap, error: str = "") -> None:
        """Keep one stock's snapshot (or that there was none, and why)."""
        try:
            if not (self._in_look and self.on):
                return
            if snap is None:
                self._add({"k": "snap", "t": self._look, "sym": symbol, "none": True, "error": error[:300]})
                return
            row = {"k": "snap", "t": self._look, "sym": symbol}
            hist = None
            for f in dataclasses.fields(snap):
                v = getattr(snap, f.name)
                if f.name in ("prior_closes", "prior_dates"):
                    continue
                if f.name == "news":
                    keys = []
                    for item in v:
                        nr = news_row(item)
                        k = _key(nr)
                        keys.append(k)
                        with self._lock:
                            new = k not in self._seen_news
                            self._seen_news.add(k)
                        if new:
                            self._add({"k": "news", "key": k, "item": nr})
                    row["news"] = keys
                    continue
                row[f.name] = _iso(v)
            closes = [float(c) for c in getattr(snap, "prior_closes", ())]
            dates = [_iso(d) for d in getattr(snap, "prior_dates", ())]
            hist = {"dates": dates, "closes": closes}
            hk = _key(hist)
            with self._lock:
                new = hk not in self._seen_hist
                self._seen_hist.add(hk)
            if new:
                self._add({"k": "hist", "key": hk, **hist})
            row["hist"] = hk
            self._add(row)
        except Exception as exc:                   # noqa: BLE001
            self._fail("snapshot", exc)

    def on_price(self, symbol: str, value) -> None:
        """Keep one price answer (the anchors and the value check ask for these)."""
        try:
            if self._in_look and self.on:
                self._add({"k": "price", "t": self._look, "sym": symbol, "v": None if value is None else float(value)})
        except Exception as exc:                   # noqa: BLE001
            self._fail("price", exc)

    def on_closes(self, symbol: str, rows) -> None:
        """Keep a daily-closes answer, only while the market is open (the closed-market grading reads many)."""
        try:
            if self._in_look and self._open and self.on:
                self._add({"k": "closes", "t": self._look, "sym": symbol,
                           "rows": [[_iso(d), float(c)] for d, c in (rows or [])]})
        except Exception as exc:                   # noqa: BLE001
            self._fail("closes", exc)

    def on_debate(self, snapshot, classical, behavioural, result=None, error: str = "") -> None:
        """Keep the Judge's verdict (or the error) for one stock."""
        try:
            if not (self._in_look and self.on):
                return
            row = {"k": "debate", "t": self._look, "sym": getattr(snapshot, "symbol", "?"),
                   "lens": [lens_print(classical), lens_print(behavioural)]}
            if result is not None:
                row["result"] = result.to_dict() if hasattr(result, "to_dict") else dict(result)
            else:
                row["error"] = error[:300]
            self._add(row)
        except Exception as exc:                   # noqa: BLE001
            self._fail("debate", exc)

    def on_minds(self, records) -> None:
        """Keep today's Minds opinions the first time the engine reads each one."""
        try:
            if not (self._in_look and self.on and self._day):
                return
            for r in records or ():
                if str(r.get("decided_at", ""))[:10] != self._day:
                    continue
                rid = r.get("id") or _key(r)
                with self._lock:
                    new = rid not in self._seen_minds
                    self._seen_minds.add(rid)
                if new:
                    self._add({"k": "minds", "t": self._look, "row": r})
        except Exception as exc:                   # noqa: BLE001
            self._fail("minds", exc)

    def _report_row(self, report) -> dict:
        decisions = []
        for d in getattr(report, "decisions", []) or []:
            decisions.append({"sym": d.get("symbol"), "action": d.get("decision"), "path": d.get("path"),
                              "conf": round(float(d.get("confidence") or 0.0), 4), "qty": d.get("executed_quantity", 0),
                              "price": d.get("price"), "debated": bool(d.get("debated")),
                              "reason": str(d.get("reason", ""))[:REASON_CHARS],
                              "guard": str(d.get("guard", ""))[:REASON_CHARS]})
        return {"k": "report", "t": self._look, "open": bool(getattr(report, "market_open", False)),
                "debates": getattr(report, "debates", 0), "decisions": decisions,
                "errors": [str(e)[:200] for e in (getattr(report, "errors", []) or [])[:40]],
                "notices": [str(e)[:200] for e in (getattr(report, "notices", []) or [])[:20]]}


class RecordingMarket:
    """The engine's market source with a copy-keeper in front. Every answer goes back unchanged."""

    def __init__(self, inner, recorder: DayRecorder):
        self._inner, self._rec = inner, recorder

    def is_open(self, now):
        """Ask the real source; a new look starts here."""
        try:
            value = self._inner.is_open(now)
        except Exception as exc:
            self._rec.begin_look(now, None, error=str(exc))
            raise
        self._rec.begin_look(now, value)
        return value

    def snapshot(self, symbol, now):
        """Ask the real source and keep a copy of the answer."""
        try:
            snap = self._inner.snapshot(symbol, now)
        except Exception as exc:
            self._rec.on_snapshot(symbol, now, None, error=str(exc) or type(exc).__name__)
            raise
        self._rec.on_snapshot(symbol, now, snap, error="" if snap is not None else "no price available")
        return snap

    def price(self, symbol):
        """Ask the real source and keep a copy of the answer."""
        value = self._inner.price(symbol)
        self._rec.on_price(symbol, value)
        return value

    def daily_closes(self, symbol):
        """Ask the real source; kept only during an open look."""
        rows = self._inner.daily_closes(symbol)
        self._rec.on_closes(symbol, rows)
        return rows

    def __getattr__(self, name):
        return getattr(self._inner, name)


class RecordingDebater:
    """The engine's debater with a copy-keeper in front. The verdict (or the error) goes back unchanged."""

    def __init__(self, inner, recorder: DayRecorder):
        self._inner, self._rec = inner, recorder

    def run(self, snapshot, classical, behavioural, rule):
        """Hold the real debate and keep a copy of the verdict."""
        try:
            result = self._inner.run(snapshot, classical, behavioural, rule)
        except Exception as exc:
            self._rec.on_debate(snapshot, classical, behavioural, error=str(exc) or type(exc).__name__)
            raise
        self._rec.on_debate(snapshot, classical, behavioural, result=result)
        return result

    def __getattr__(self, name):
        return getattr(self._inner, name)


class RecordingMindsBook:
    """The engine's Minds book with a copy-keeper on ``records``; writing and grading pass straight through."""

    def __init__(self, inner, recorder: DayRecorder):
        self._inner, self._rec = inner, recorder

    def records(self):
        """Read the real book and keep today's new opinions."""
        rows = self._inner.records()
        self._rec.on_minds(rows)
        return rows

    def __getattr__(self, name):
        return getattr(self._inner, name)


def install(engine, data_dir: Optional[str] = None) -> Optional[DayRecorder]:
    """Wrap the engine's market, debater and Minds book. Returns the recorder, or None (off, or anything failed)."""
    try:
        where = data_dir or engine.data_dir
        if not recording_enabled(where):
            log.info("replay recorder: off")
            return None
        rec = DayRecorder(where)
        fd = getattr(engine, "fd", None)
        rec.config = {"debater": engine.debater is not None, "plan": getattr(engine, "plan", None) is not None,
                      "fd": dataclasses.asdict(fd) if fd is not None and dataclasses.is_dataclass(fd) else None}
        market = RecordingMarket(engine.market, rec)
        debater = RecordingDebater(engine.debater, rec) if engine.debater is not None else None
        book = RecordingMindsBook(engine.minds_book, rec)
        engine.market, engine.minds_book = market, book     # all built first, then swapped in together
        if debater is not None:
            engine.debater = debater
        log.info("replay recorder: on (%s)", os.path.join(where, DIR_NAME))
        return rec
    except Exception as exc:                       # noqa: BLE001 - never stop a session over the recorder
        log.warning("replay recorder: not started (%s); trading is not affected", str(exc)[:200])
        return None


def end_look(recorder: Optional[DayRecorder], report) -> None:
    """Called by the session loop after each cycle. Safe with None and never raises."""
    if recorder is None:
        return
    try:
        recorder.end_look(report)
    except Exception:                              # noqa: BLE001
        pass
