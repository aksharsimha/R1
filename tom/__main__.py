"""Run TOM from the command line.

    python -m tom                                  # one cycle, then exit
    python -m tom --loop --every 15 --until 12:30  # a cycle every 15 min until 12:30 IST
    python -m tom --minds                          # run the Minds once (morning forecasts), then exit
    python -m tom --filter                         # rank the pool and save the day's watchlist, then exit

The loop is what a scheduled task calls for a trading session. Output goes to
the console and is appended to ``tom_data/runner.log``.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time as time_module
from datetime import datetime, time, timedelta

from tom.data import LiveMarketData
from tom.debate import Debate
from tom.engine import DEFAULT_DATA_DIR, IST, CycleReport, FilterReport, MindsReport, TomEngine, now_ist
from tom.history_feed import default_history_feed
from tom.minds import MindsPanel
from tom.nse_universe import default_universe
from tom.settings import FdPlan

log = logging.getLogger("tom")


def _setup_logging(data_dir: str) -> None:
    os.makedirs(data_dir, exist_ok=True)
    # The Windows console is cp1252; debate text from the LLM can contain any character.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    handlers = [logging.StreamHandler(sys.stdout),
                logging.FileHandler(os.path.join(data_dir, "runner.log"), encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=handlers)


def _log_report(report: CycleReport) -> None:
    log.info("cycle at %s | market %s | decisions %d | debates %d | trades %d | outcomes filled %d",
             report.started_at[:19], "open" if report.market_open else "closed",
             len(report.decisions), report.debates, len(report.trades), report.outcomes_filled)
    if report.note:
        log.info("  %s", report.note)
    for d in report.trades:
        log.info("  %s %d %s @ %.2f (%s) %s", d["decision"], d["executed_quantity"], d["symbol"],
                 d["price"], d["path"], d["reason"])
    if report.coach:
        log.info("  coach: %s", report.coach.reason)
        for change in report.coach.changes:
            log.info("    - %s", change)
        for goal in report.coach.scorecard:
            log.info("    goal [%s] %s: %s (target %s)", goal.status, goal.label, goal.actual, goal.target)
    for notice in report.notices:
        log.warning("  >> %s", notice)
    for error in report.errors:
        log.warning("  ! %s", error)


def _log_minds(report: MindsReport) -> None:
    log.info("minds run at %s | opinions %d | graded %d", report.started_at[:19],
             report.opinions, report.graded)
    if report.note:
        log.info("  %s", report.note)
    for name, s in report.scores.items():
        hr = s["hit_rate"]
        log.info("  %s: %d opinions, %d graded, hit rate %s", name, s["opinions"], s["graded"],
                 f"{hr:.0%}" if hr is not None else "n/a")
    for error in report.errors:
        log.warning("  ! %s", error)


def _log_filter(report: FilterReport) -> None:
    log.info("filter run at %s | scanned %d | liquid %d | ranked %d | watchlist %d",
             report.started_at[:19], report.scanned, report.liquid, report.ranked, len(report.top))
    if report.note:
        log.info("  %s", report.note)
    for pick in report.top[:10]:
        log.info("  %s: %.0f pts (%s)", pick["symbol"], pick["points"], pick["reason"])
    for error in report.errors:
        log.warning("  ! %s", error)


def _parse_hhmm(text: str) -> time:
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))


def _next_slot(now: datetime, every_minutes: int) -> datetime:
    """The next wall-clock multiple of ``every_minutes`` (e.g. :00, :15, :30, :45)."""
    base = now.replace(second=0, microsecond=0)
    minutes_past = (base.hour * 60 + base.minute) % every_minutes
    return base + timedelta(minutes=every_minutes - minutes_past)


def main(argv: list[str] | None = None) -> int:
    """Command line: one cycle, or --loop for a session."""
    parser = argparse.ArgumentParser(prog="python -m tom", description="Run TOM's paper-trading cycles.")
    parser.add_argument("--loop", action="store_true", help="keep running cycles until --until")
    parser.add_argument("--every", type=int, default=15, help="minutes between cycles (default 15)")
    parser.add_argument("--until", type=_parse_hhmm, default=time(15, 30), help="stop time, HH:MM IST")
    parser.add_argument("--minds", action="store_true", help="run the Minds once (morning forecasts), then exit")
    parser.add_argument("--filter", action="store_true", help="rank the pool and save the day's watchlist, then exit")
    args = parser.parse_args(argv)

    _setup_logging(DEFAULT_DATA_DIR)
    debater = Debate.from_environment()
    log.info("debate: %s", "on (Groq)" if debater else "off (no GROQ_API_KEY)")
    engine = TomEngine(LiveMarketData(), debater=debater, minds=MindsPanel.default(),
                       universe_source=default_universe(DEFAULT_DATA_DIR), fd=FdPlan(),
                       history_feed=default_history_feed(DEFAULT_DATA_DIR))

    if args.filter:
        _log_filter(engine.run_filter())
        return 0

    if args.minds:
        _log_minds(engine.run_minds())
        return 0

    if not args.loop:
        _log_report(engine.run_cycle())
        return 0

    log.info("TOM session started: a cycle every %d min until %s IST", args.every, args.until.strftime("%H:%M"))
    recorder = _start_recorder(engine)          # DAY REPLAY: copies what each look was given; never changes a trade
    keep_awake(True)
    try:
        while True:
            report = None
            try:
                report = engine.run_cycle()
                _log_report(report)
            except Exception:
                log.exception("cycle crashed; trying again next slot")
            _end_recorder_look(recorder, report)
            now = now_ist()
            wake = _next_slot(now, args.every)
            if wake.astimezone(IST).time() > args.until or wake.date() != now.date():
                break
            time_module.sleep(max(1.0, (wake - now_ist()).total_seconds()))
    finally:
        _end_recorder_look(recorder, None)
        keep_awake(False)
    log.info("TOM session finished")
    return 0


def _start_recorder(engine):
    """DAY REPLAY (24 Dec 2026): wrap the engine's inputs with the recorder; None if it is off or can't start."""
    try:
        from tom import replay_recorder
        return replay_recorder.install(engine)
    except Exception as exc:                       # the recorder must never stop a session
        log.warning("replay recorder: not started (%s)", str(exc)[:200])
        return None


def _end_recorder_look(recorder, report) -> None:
    """Write the finished look to the day file; any recorder fault is swallowed."""
    if recorder is None:
        return
    try:
        recorder.end_look(report)
    except Exception:
        pass


# Windows SetThreadExecutionState flags.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake(on: bool) -> bool:
    """Ask Windows not to sleep while a session runs (no settings changed; ends with the session)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
        ok = bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        ok = False
    log.info("keep awake %s: %s", "on" if on else "off", "ok" if ok else "not available")
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
