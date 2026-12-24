# Learn TOM: a guide to what we built

This guide is for coming back to TOM after weeks away, or for a teammate
seeing him for the first time. Read it top to bottom once, then use it as a reference.

**The four documents and when to use them:**

| Document | Use it to… | Kept true by |
|---|---|---|
| **GUIDE.md** (this file) | Understand how TOM works and how to change him safely | Written by hand; update it when a part changes |
| [DECISIONS.md](DECISIONS.md) | See *why* things are the way they are, and what was rejected | Written by hand; add a line for every decision |
| [MAP.md](MAP.md) | Look up any part, model or resource: its job, status, phase, source, licence | **Generated** from `tom/mind.py` |
| [CODE_INDEX.md](CODE_INDEX.md) | Find which file and function does something | **Generated** from the source code |

MAP.md and CODE_INDEX.md are rebuilt with `python -m tom.docs`. A test fails if
they don't match the code, so they can't quietly go out of date.

---

## 1. What TOM is, in five sentences

1. TOM ("To Optimize MICHAEL") is QUEST's **paper-trading agent**. He trades a
   **₹1,00,000 virtual account**, never real money.
2. Every 15 minutes in market hours he reads **news and prices** for 17 large NSE
   stocks, looks at each through **two lenses**, and decides **buy, sell or hold**.
3. Close calls go to a **debate** (Bull vs Bear, then a Judge) on Groq. Every
   order passes a **risk guard** of hard limits written in code.
4. A **Reviewer** writes down every decision and later checks how it turned out.
   A **Coach** grades him daily and adjusts his settings every Saturday.
5. TOM **never tells a user what to trade** (SEBI). He's an educational simulation.

---

## 2. The picture

```
 Data ──► Classical lens ─┐
 (prices,                 ├─► Trade brains ──► TOM decides ──► Risk guard ──► Paper account
  news)   Behavioural lens┘   (rules, debate)                                     │
                                   ▲                                              ▼
                                   └──── Coach (Saturday) ◄──── Reviewer (daily) ─┘
```

The full map with every part is in [MAP.md](MAP.md), and in the TOM tab under "TOM's mind".

---

## 3. Follow one cycle through the code

This is exactly what happens when a cycle runs, with the file and function for
each step. Open the files alongside this list.

1. **Something starts a cycle.** That's the scheduler (`python -m tom --loop`, in
   `tom/__main__.py`) or the "Run one cycle now" button in the TOM tab
   (`quest_app/tabs/tom.py`). Both call **`TomEngine.run_cycle()`** in `tom/engine.py`.
2. **Is the market open?** If not, TOM doesn't trade. He only fills in outcomes,
   and the Coach writes its note or does its weekly review. (`_run_cycle`,
   `_coach_step`)
3. **Load the account and the current settings.** The account comes from
   `PaperBroker.load()` (it uses QUEST's own `virtual_trading.py`). The settings
   are the latest saved version, from `SettingsStore.current()` in `tom/settings.py`.
4. **Fetch a snapshot for every stock, in parallel.** Each one comes from
   `LiveMarketData.snapshot()` in `tom/data.py`:
   - **Price:** `virtual_trading.get_quote` (FYERS → NSE → Yahoo).
   - **6 months of daily closes:** `daily_closes()`.
   - **News:** `news_sentiment.get_asset_sentiment` → `news_sources.fetch_news`
     (Google News first, Yahoo as backup), with listing pages and duplicates filtered out.
     Headlines about the same event are then merged and counted once, and stories about a
     subsidiary or namesake count for less (`tom/events.py`).
   - **Every headline scored by all three news models:** `SentimentEnsemble.score()` in `tom/sentiment.py`.
   - **Market mood:** the NIFTY 50 move.
5. **Safety first.** Stop-losses are sold (`RiskGuard.stop_loss_exits`), and the
   core index fund is topped up or trimmed if it has drifted (`RiskGuard.core_order`).
6. **Both lenses score every stock** (`tom/lenses.py`):
   - **`ClassicalLens.evaluate`:** news sentiment (using the current 80/10/10
     weights) plus trend and breakout. With no news, it uses the price strategies only.
   - **`BehaviouralLens.evaluate`:** overreaction fade, underreaction drift, RSI
     extremes and the herding check.
   - Each returns a `LensView`: an action, a score from −1 to +1, a confidence,
     and reasons in plain English.
7. **TOM's rule call** (`Tom.decide` in `tom/agent.py`):
   - Lenses agree and confident → **confirm**.
   - Lenses agree but weak → **veto**.
   - Lenses disagree → **tie-break**.
   - One lens has no opinion → it **abstains**.
8. **Close calls are debated** (`_run_debates` in `tom/engine.py`, `Debate.run` in
   `tom/debate.py`). The Bull argues, the Bear answers, the Judge decides. That's
   at most 3 debates per cycle and 120 Groq calls a day. **`Tom.consider_debate`**
   only accepts a side that a lens supported, at TOM's confidence bar. If the debate
   fails, is rate-limited or the day's budget is spent, TOM **does not buy** that
   close call (a protective sell still works). Once a close call resolves to HOLD it
   **lasts the trading day** and isn't re-debated unless a newer headline arrives.
9. **The risk guard checks each order** (`RiskGuard.check_buy` / `check_sell` in
   `tom/risk_guard.py`). It can only shrink or block an order.
10. **The paper trade** happens in `PaperBroker.buy` / `sell`, which also charges real Indian
    costs (`tom/costs.py`). TOM only **adds** to a holding (a top-up) when there is new
    evidence — a news event newer than his last buy, or a fresh breakout to a new high —
    and never beyond the 10%-per-stock cap.
11. **The Reviewer journals it** (`Reviewer.record` in `tom/reviewer.py`), one
    line in `tom_data/journal.jsonl`. The line holds what TOM saw, each lens and
    model, the debate and the order.
12. **Outcomes are filled in later** (`Reviewer.fill_outcomes`): 1, 5 and 20 trading days on.
13. **TOM's value is noted next to the NIFTY index fund** (`tom/performance.py`), shown in the tab as "TOM vs NIFTY 50".

---

## 4. Each part in plain words

**The two lenses.** The *classical* lens asks what the news *should* do to the
price. The *behavioural* lens asks how the *crowd* is likely to get it wrong. TOM
needs both: news alone misses panics, and crowd rules alone miss real news.

**The news models.** Every headline is scored by three AI models. DeBERTa counts
80%, and DistilRoBERTa and FinBERT count 10% each. When the three disagree, the
lens trusts the news less. The Coach can change the split. FinBERT's licence is
non-commercial, so it leaves in Phase 3.

**The debate.** The Bull, Bear and Judge are all `gpt-oss-120b` on Groq. The
design follows the TradingAgents paper; the code is ours. The debate only runs on
close calls, so clear calls cost nothing.

**The risk guard.** Plain code, no AI:
- 2% daily loss limit
- 10% per stock
- 5% stop-loss
- 11 positions at most
- 10% cash always kept
- no short-selling
- 60% of the account in the NIFTYBEES core
- up to 30% in TOM's own picks

Only a person can change these, by editing `RiskLimits` and `CoreSatellitePlan` in `tom/settings.py`.

**The Reviewer.** The memory. Without it, nobody can grade anything.

**The Coach.** The teacher:
- **After every trading day's close,** it grades TOM and writes in its notepad
  (`tom_data/coach_notepad.jsonl`) what it *would* change.
- **On Saturday,** it changes things in small steps: trust in each lens, TOM's
  confidence bar, and the news models' split.
- **Every change is a new, numbered settings version with its reason,** so any of them can be undone.

**TOM's mind register** (`tom/mind.py`). The list of every part and what it's made
to do. The tab, the maps and MAP.md are all drawn from it.

---

## 5. Where things live

| What | Where |
|---|---|
| TOM's code | `tom/` (one file per part; see CODE_INDEX.md) |
| News sources | `news_sources.py` and `news_sentiment.py` (shared with the rest of QUEST) |
| The TOM tab | `quest_app/tabs/tom.py` (Education sidebar, below MICHAEL) |
| Tests | `tests/test_tom.py`, `tests/test_news_sources.py` |
| TOM's data (not in git) | `tom_data/`: the account, `journal.jsonl`, `settings.json`, `state.json`, `coach_notepad.jsonl`, `runner.log` |
| Downloaded news models | Your Hugging Face cache (`~/.cache/huggingface`) |
| Groq key | `GROQ_API_KEY` in `.streamlit/secrets.toml` (the same one MICHAEL uses) |

---

## 6. Recipes: doing common things safely

**Run TOM once, or for a session**

```powershell
python -m tom
python -m tom --loop --every 15 --until 12:30
```

**Run the tests** (they need about 2 seconds and no internet)

```powershell
python -m unittest tests.test_tom tests.test_news_sources -v
```

**After changing any TOM code:** regenerate the docs, then run the tests.

```powershell
python -m tom.docs
```

**Add a new model or part**
1. Add an entry to `REGISTER` in `tom/mind.py`, with `status="next"` and its job,
   source, size and licence.
2. Give it a phase in `PHASE_OF`.
3. Build it, add tests, and switch the status to `"built"`.
4. Regenerate the docs. From Phase 2 on, it also has to pass shadow mode in the Model lab.

**Change a risk limit:** edit `RiskLimits` in `tom/settings.py`. The register test
then fails until you rename the matching entry in `tom/mind.py`. That's deliberate,
so the docs can't lie about the limits.

**Undo a Coach change:** in Python, run
`SettingsStore("tom_data").rollback(<version>, now=now_ist())`. The TOM tab lists
every version and its reason.

**Read why TOM made a trade:** look at the TOM tab → Reviewer's journal, or open
`tom_data/journal.jsonl`. Each line has the lens reasons, the model scores, the
debate text and the guard's verdict.

---

## 7. Glossary

| Word | Meaning |
|---|---|
| Cycle | One pass over all stocks: fetch, judge, decide, guard, trade, journal |
| Lens | A way of judging a stock that gives an action, a score, a confidence and reasons |
| Confidence bar | The minimum confidence TOM needs to trade (starts at 55%; the Coach can move it) |
| Tie-break | The lenses disagree, so TOM decides between them |
| Veto | The lenses agree, but too weakly, so TOM holds |
| Abstain | A lens with no opinion sits out instead of blocking the other |
| Core / satellite | 60% held in a NIFTY index fund / up to 30% in TOM's own picks |
| Shadow mode | A new model runs and is graded but never trades (Phase 2) |
| Phase | A build step in `tom/mind.py`; Phase 0 is what exists today |
| Settings version | A saved copy of TOM's tunable settings, numbered, with the reason for the change |

---

## 8. Reading order for the code

Start with `tom/engine.py` and read `run_cycle` down. Every other file is called
from there, in this order: `data.py` → `sentiment.py` → `lenses.py` →
`strategies.py` → `agent.py` → `debate.py` → `risk_guard.py` → `reviewer.py` →
`coach.py` → `settings.py`. [CODE_INDEX.md](CODE_INDEX.md) lists them in the same
order, with every function and what it does.
