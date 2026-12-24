# TOM — To Optimize MICHAEL

TOM is QUEST's paper-trading agent. He reads the news and the price charts,
decides what to buy or sell, explains why, and trades a **₹1,00,000 virtual
account**. Every decision is written down so it can be checked later. A Coach
writes notes on his record after every trading day and, each Saturday, adjusts
his settings to fix his mistakes.

> **Virtual money only. TOM never tells a user what to trade.** He is an
> educational simulation, not investment advice (SEBI). He has no real-money
> or broker order code at all.

He lives in the **Education** side of QUEST, in the sidebar right below MICHAEL.

### 📚 Documentation (start here when you come back to TOM)

| Doc | What it's for |
|---|---|
| [docs/GUIDE.md](docs/GUIDE.md) | **Learn TOM:** how a cycle flows through the code, each part in plain words, recipes for safe changes, glossary |
| [docs/DECISIONS.md](docs/DECISIONS.md) | **Why** every choice was made, and what was rejected |
| [docs/MAP.md](docs/MAP.md) | Every part, model and resource with its job, status, phase and licence. *Generated.* |
| [docs/CODE_INDEX.md](docs/CODE_INDEX.md) | Every file, class and function, and what each does. *Generated.* |
| [TODO.md](TODO.md) | What's next, phase by phase |
| [SAGE.md](SAGE.md) | **TOM's mind (v2):** one job (the Gatekeeper: approve only proposals that pay after costs), one score (Net Edge), a nightly learning loop from every proposal, a speed governor, a self-evolving outer loop, and the science and 2026 research behind it. Design only |
| [../deploy/server/README.md](../deploy/server/README.md) | Putting TOM on any Ubuntu server |

After changing any TOM code, run `python -m tom.docs`. The tests fail if the generated docs don't match the code.

---

## How one cycle works

A cycle runs every 15 minutes during market hours (9:15 AM – 3:30 PM IST).

1. **News and prices come in.** Headlines come from Google News (India
   edition), with Yahoo as backup. Prices come from FYERS, NSE or Yahoo.
2. **Three AI models read every headline.** Each gives a score from −1 (bad
   news) to +1 (good news). TOM blends them 80/10/10 and checks how much they agree.
3. **Two lenses form a view on each stock.**
   - **Classical lens** asks what the news *should* do to the price. It uses
     news, price trend and breakouts.
   - **Behavioural lens** asks how the *crowd* is likely to get it wrong. It
     looks for overreaction, underreaction, panic or euphoria (RSI) and herding.
   - With no news, both lenses fall back to fixed price strategies.
4. **TOM makes a rule call.**
   - The lenses agree and TOM is confident → he confirms.
   - The lenses agree but are weak → he vetoes.
   - The lenses disagree → he breaks the tie.
5. **Close calls go to a debate** on Groq. A **Bull** argues for the trade, a
   **Bear** argues back, and a **Judge** decides BUY, SELL or HOLD. TOM only
   follows a side at least one lens supported. Clear calls skip the debate.
6. **The risk guard checks every order.** It's plain code with hard limits. It
   can shrink or block an order, never enlarge it.
7. **The paper trade happens.** 60% of the account sits in a NIFTY 50 index
   fund (the *core*), and TOM trades up to 30% (the *satellite*).
8. **The Reviewer journals the decision.** It stores what TOM saw, what each
   lens and model said, the debate, and the order. Price outcomes are added
   1, 5 and 20 trading days later.
9. **The Coach keeps a notepad.** After each trading day's close, it grades the
   record and writes down what it *would* change. **On Saturday** (Sunday if
   Saturday's run is missed) it reviews the whole Mon–Fri week and makes the
   changes as one new settings version. It
   grades the lenses, TOM's trades and each news model, then nudges the settings.

---

## The parts

| File | What it does |
|---|---|
| `engine.py` | Runs one full cycle and wires every part together. The single entry point is `TomEngine.run_cycle()`. |
| `data.py` | Live prices, daily history, news and market mood (NIFTY change) for each stock. |
| `sentiment.py` | The three news models: loads them once, scores headlines, falls back if a model fails. |
| `lenses.py` | Classical and behavioural lenses, including the model-agreement check. |
| `strategies.py` | Fixed price strategies for days with no news: moving-average trend, 20-day breakout, RSI extremes. |
| `agent.py` | TOM's decision rules (confirm, veto, tie-break) and how he treats a debate verdict. |
| `debate.py` | Bull, Bear and Judge on Groq, with limits and the daily call budget. |
| `events.py` | Merges headlines about one event; discounts subsidiary and namesake stories. |
| `costs.py` | Indian trading costs on every paper trade. |
| `performance.py` | TOM against holding the NIFTY index fund: return and biggest drop. |
| `risk_guard.py` | Hard limits, stop-loss and core rebalancing. |
| `reviewer.py` | The journal (`journal.jsonl`), filling in outcomes, and classifying losses. |
| `coach.py` | Grades the record and saves new settings versions. |
| `settings.py` | Tunable settings (versioned), fixed risk limits and the core-satellite plan. |
| `market_calendar.py` | Trading days, skipping weekends and NSE holidays. |
| `models.py` | Shared data types (snapshot, lens view, decision and so on). |
| `mind.py` | **TOM's mind register:** 115 entries across 13 branches, covering every model, rule, risk limit, data feed, tool, schedule item, candidate and ruled-out option. Each has what it's made to do (or why it was ruled out), its status (built, next, later, optional, avoided), size, licence and where it runs. The tab and the mind map are drawn from it; tests check it matches the code. |
| `__main__.py` | Command-line runner: `python -m tom`. |
| `../quest_app/tabs/tom.py` | The TOM tab in the app. |
| `../news_sources.py` | Google News + Yahoo news chain, shared by the whole app. |

---

## Strategies

| Strategy | Lens | Buy signal | Sell signal |
|---|---|---|---|
| News sentiment | Both | Recent news is positive | Recent news is negative |
| Moving-average trend | Classical | 20-day average above the 50-day | 20-day average below the 50-day |
| 20-day breakout | Classical | New 20-day high | New 20-day low |
| Short-term trend | Classical | Above the 20-day average and up over 5 days | The opposite |
| Overreaction fade | Behavioural | Fell 4%+ in a day | Rose 4%+ in a day |
| Underreaction drift | Behavioural | Strong good news the price ignored | Strong bad news the price ignored |
| RSI extremes | Behavioural | RSI under 30 (panic) | RSI over 70 (euphoria) |
| Herding check | Behavioural | — | Cuts confidence by 30% when NIFTY moves 1.5%+ |

TOM never short-sells. A SELL only exits a stock he holds.

---

## Settings

### Tunable by the Coach (every change is a new, roll-back-able version)

| Setting | Start | Coach range | Meaning |
|---|---|---|---|
| `classical_weight` / `behavioural_weight` | 0.5 / 0.5 | 0.2–0.8 | How much TOM trusts each lens |
| `act_threshold` | 0.25 | 0.15–0.45 | Score a lens needs before it says BUY/SELL |
| `min_confidence` | 0.55 | 0.40–0.80 | TOM's confidence bar for trading |
| `sentiment_deberta` | 0.80 | 0.05–0.90 | Weight of the main news model |
| `sentiment_distilroberta` | 0.10 | 0.05–0.90 | Weight of checker 1 |
| `sentiment_finbert` | 0.10 | 0.05–0.90 | Weight of checker 2 |

**How the Coach moves them:**
- It moves one step at a time (0.05 for weights, 0.02 for the confidence bar).
- It only acts with enough evidence: 20 graded calls per lens or news model,
  and 5 graded trades for the confidence bar.

### Fixed (not tuned by the Coach)
News share of the classical lens 0.6 · overreaction 4% · underreaction 1% ·
herding 1.5% · news must be under 48 hours old · buy size 8% × confidence ·
RSI 14 days (30/70) · averages 20 and 50 days · breakout 20 days.

### Hard limits — fixed in code, only a person can change them
| Limit | Value |
|---|---|
| Daily loss limit (stop opening positions) | 2% |
| Most in one stock | 10% of the portfolio |
| Stop-loss | 5% below average cost |
| Most stock positions | 6 (the core fund isn't counted) |
| Cash always kept | 10% |
| Core | 60% in NIFTYBEES, rebalanced only outside 55–65% |
| Satellite stocks | up to 30% |

### Debate limits
At most 3 debates per cycle, run one at a time · 120 Groq calls per day · each
call times out after 25 s · after a rate limit (HTTP 429), the rules decide for
the rest of that cycle · the Judge's confidence is capped at 90%.

---

## AI models

| Model | Parameters | Job | Licence |
|---|---|---|---|
| `mrm8488/deberta-v3-ft-financial-news-sentiment-analysis` | 142M | Main news reader (80%) | MIT |
| `mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis` | 82M | Checker (10%) | Apache-2.0 |
| `ProsusAI/finbert` | 110M | Checker (10%) | **CC BY-NC-SA 4.0 — non-commercial** |
| Groq `openai/gpt-oss-120b` | ~117B (~5B active) | Bull, Bear, Judge | Groq API (your key) |

- **Where they run:** the three news models run on the laptop's CPU (about
  0.2 s per headline after loading) and are stored in the Hugging Face cache.
  Groq runs in the cloud, using `GROQ_API_KEY` from the environment or
  `.streamlit/secrets.toml`.
- **The debate is our own code.** It follows the TradingAgents paper
  (arXiv 2412.20138). No TradingAgents code is used.

---

## How to run it

**In the app:** Education → TOM → **Run one cycle now**. With the market closed,
TOM only reviews outcomes; he never trades on stale prices.

**From a terminal:**

```powershell
python -m tom                                   # one cycle
python -m tom --loop --every 15 --until 12:30   # a session until 12:30 IST
python -m unittest tests.test_tom tests.test_news_sources -v
```

**First week, scheduled as one-off Windows tasks:**

| Task | When | What runs |
|---|---|---|
| QUEST TOM session | Fri 4 Dec, 9:10–12:30 | A cycle every 15 minutes (trading) |
| QUEST TOM daily review | Fri 4 Dec, 15:45 | Fills outcomes and writes the Coach's notepad entry |
| QUEST TOM weekly coach | Sat 5 Dec, 10:00 | The Coach reviews the week and changes settings |

Keep the laptop on and logged in. Do the FYERS login (`python fyers_login.py`)
before 9:15. Remove the tasks once they've run:

```powershell
Get-ScheduledTask -TaskName "QUEST TOM*" | Unregister-ScheduledTask -Confirm:$false
```

### TOM's data (`tom_data/`, not in git)
| File | Contents |
|---|---|
| `users/tom/virtual_trading.json` | The paper account (same format as students' accounts) |
| `journal.jsonl` | One line per decision, with the full snapshot, lens views, model scores, debate and outcomes |
| `settings.json` | Every settings version and why it changed |
| `state.json` | Day-start value, last Coach note and weekly review, today's Groq budget |
| `coach_notepad.jsonl` | The Coach's daily notes: grades and what it would change |
| `runner.log` | Output of scheduled sessions |

---

## Tests

167 automated tests pass, and they run offline in about 2 seconds:
- `tests/test_tom.py`: 97 TOM tests (lenses, strategies, decisions, risk guard, mind register,
  core-satellite, news models, debate, Reviewer, Coach, full cycles, paper account)
- `tests/test_news_sources.py`: 15 news tests (including the news-archive safety tests)
- 55 existing app tests, still passing

Live dry runs were also done on real prices, news, models and Groq, in temporary folders.

---

## Known weaknesses

1. **No backtest yet.** The tests show the logic works, not that it makes money.
2. **Trading costs are estimates.** Brokerage, depository charge, slippage and the index-fund STT rate are assumptions.
3. **FinBERT's model is non-commercial.** It must go before paid QUEST.
4. **The news models are overconfident and can all miss mixed headlines.**
   Example: "Infosys slides, outperforms competitors" was scored +0.94 by all three.
5. **The agreement check is loose.** It's averaged per story; the 60% bar may need raising.
6. **The Bull and Bear sometimes misread numbers in the brief.**
7. **Groq's free tier** may block the 2nd or 3rd debate in a busy cycle. The
   rules decide those, so nothing breaks.
8. **Similar headlines are merged by shared words,** so differently worded copies can still slip through.
9. **Google News is an unofficial feed.** It can change without notice.

See [TODO.md](TODO.md) for what's next.

---

## Changes made (3 Dec 2026)

### New
- **`tom/` package (15 files):** the whole agent described above.
- **`quest_app/tabs/tom.py`:** the TOM tab, showing the account, the journal
  with a debate column, the settings and their history, and the risk limits.
- **`news_sources.py`:** a news chain that tries Google News first and Yahoo second.
  - It drops quote, prediction and option-chain pages, and duplicates.
  - It maps tickers to the names the press uses (e.g. "Sun Pharma").
- **`tests/test_tom.py`, `tests/test_news_sources.py`:** 99 new tests.

### Changed in existing files
- **`quest_app/main.py`:** adds the TOM page to the Education sidebar, below MICHAEL.
- **`edu_db.py`:** remembers TOM as the last-visited Education page.
- **`news_sentiment.py`:**
  - Uses `news_sources.fetch_news` instead of `yfinance` news directly.
  - Searches by real company name instead of the ticker.
  - Returns a `source` field.
  - The output format is otherwise unchanged, so the News tab and MICHAEL keep working.
- **`.gitignore`:** ignores `tom_data/`.
- **`.claude/launch.json`:** adds a "TOM tab preview" server entry (dev only).
- **`news_archive.json`:** grew with the Google News articles fetched during testing (runtime data).

### Why the news changed
yfinance's news call uses a Yahoo internal address (`/xhr/ncp`) that now
returns 404 for every stock. yfinance 1.3.0 reports this as "YAHOO! FINANCE IS
CURRENTLY DOWN!". yfinance 1.8.0 reaches news again, but for NSE stocks Yahoo
returns unrelated US stories. Google News (India edition) gives relevant,
timestamped Indian coverage for free.

### Order of decisions tonight
1. Rule-based TOM with two lenses and a risk guard.
2. Strategies for days with no news.
3. ₹1 lakh account with no SIP top-ups.
4. Core-satellite as the default plan.
5. FinBERT added.
6. Google News fix.
7. Two checker models (80/10/10).
8. Groq Bull/Bear/Judge debate.
9. DeBERTa swapped in as the main model (licence).
10. The Coach can tune the 80/10/10 split.
