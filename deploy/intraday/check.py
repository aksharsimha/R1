"""Safety and wiring check for Intraday TOM, run inside his sandbox. One real look at the market, in a throwaway account."""
import os, sys, tempfile, logging
os.chdir(os.path.expanduser("~/tom_intraday")); sys.path.insert(0, os.getcwd()); logging.disable(logging.CRITICAL)
for p in ("~/tom/tom_data/journal.jsonl", "~/tom/tom_data/users/tom/virtual_trading.json", "~/tom_shadow/run_shadow.sh"):
    try: open(os.path.expanduser(p)).close(); print("FAIL: can open", p)
    except OSError as e: print("ok: cannot open", p, "-", e.strerror)
try: open(os.path.expanduser("~/tom/x_test"), "w").close(); print("FAIL: can write in TOM's folder")
except OSError as e: print("ok: cannot write in TOM's folder -", e.strerror)
print("debate key visible:", "GROQ_API_KEY" in os.environ)
import fyers_feed
import virtual_trading as v, tom.intraday as I, tom.engine as E, resource
from tom.data import LiveMarketData
gate = I.SharedFyers(fyers_feed); NAMES = ("HDFCBANK", "SUNPHARMA", "MEDANTA", "ANGELONE", "CUPID")
print("FYERS combined request returned", gate.refresh(NAMES), "of", len(NAMES) + 1, "(0 = today's shared limit is used up)")
print("code folder:", os.path.dirname(os.path.dirname(I.__file__)), "| records:", E.DEFAULT_DATA_DIR)
print("price source:", {s: (v.get_quote(s) or {}).get("source") for s in ("HDFCBANK", "CUPID", "SUNPHARMA")})
d = tempfile.mkdtemp(); e = I.build(LiveMarketData(), data_dir=d, universe=("HDFCBANK", "SUNPHARMA", "MEDANTA", "ANGELONE"), max_workers=2)
r = e.run_cycle(); print("one real cycle:", len(r.decisions), "decisions, errors:", r.errors)
for x in r.decisions: print("   ", x.get("symbol"), x.get("action"), str(x.get("reason"))[:110], "| qty", x.get("executed_quantity"))
print("FYERS requests made by this whole check:", gate.sent)
print("peak memory MB:", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
