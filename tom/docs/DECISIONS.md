# TOM's decision log

Why TOM is the way he is. One entry per decision, newest at the bottom. When
something changes, **add a new entry**; don't rewrite old ones. Then this file
shows how TOM's thinking evolved.

Format: **what was decided** · *why* · rejected alternatives.

---

## 3 Dec 2026: Founding decisions

1. **TOM is a paper-trading agent on virtual money only, and never advises users.**
   *Why:* trade suggestions to users would be investment advice, which needs SEBI
   registration. Real money is out of scope.
2. **The name is TOM, "To Optimize MICHAEL".** MICHAEL stays the chat persona;
   TOM is the one who trades. His tab sits in Education, below MICHAEL.
3. **Two lenses, classical and behavioural.**
   *Why:* classical economics says what the news *should* do; behavioural
   economics says how the crowd gets it wrong.
4. **No trade happens without TOM's yes.**
   - Lenses agree → TOM confirms or vetoes.
   - Lenses disagree → TOM breaks the tie.
5. **A risk guard in plain code that no AI can change.** Only a person edits the limits.
   *Why:* one bad news day plus an overconfident agent can wipe out an account.
6. **The Reviewer journals every decision with a snapshot of what TOM knew.**
   *Why:* TOM must be judged on the information he had, not on hindsight.
7. **The Coach applies changes automatically** (no approval step), in small,
   bounded, reversible steps. It changes settings, never code.
   *Rejected:* letting the Coach edit code, because one bad automatic edit could
   break TOM silently.
8. **No git push yet** (Akshar). Work stays local and uncommitted until he says so.

## 3 Dec 2026: Money and strategy

9. **₹1,00,000 starting capital, with no monthly SIP top-ups.**
   *Why:* TOM's returns should come only from his own trading.
10. **TOM trades even with no news, using fixed strategies:** moving-average
    trend, 20-day breakout and RSI extremes. If the news feed breaks, he falls back
    to these instead of skipping the stock.
11. **Core-satellite is the default plan:**
    - 60% in NIFTYBEES, held, and rebalanced only outside 55–65%
    - up to 30% in TOM's own picks
    - 10% kept as cash
12. **A lens with no opinion abstains** instead of blocking the other.
    *Why:* before this rule, a silent lens quietly prevented every trade.
13. **The first live session was Fri 4 Dec, 9:10–12:30,** on one-off Windows tasks.

## 3 Dec 2026: News

14. **Google News (India edition) is the first news source; Yahoo is the backup.**
    *Why:* yfinance's news address (`/xhr/ncp`) returns 404 for every stock.
    yfinance 1.8 works again, but returns unrelated US stories for NSE stocks.
    *Rejected:*
    - Yahoo search news: off-topic results.
    - Paid news APIs: not needed yet (see the TODO list for production).
15. **Listing pages, option chains and duplicate stories are filtered out.** Press
    names are used for searches (e.g. "Sun Pharma").

## 3 Dec 2026: AI models

16. **Three news models score every headline, always all three.**
    - The split starts at 80/10/10.
    - When the models disagree, the lenses lower their confidence.
    - If one model fails, the others' weights scale up to cover it.
17. **DeBERTa-v3 is the main model (80%), not FinBERT.**
    *Why:* FinBERT's model weights are CC BY-NC-SA 4.0, which is non-commercial.
    It stays as a 10% checker until Phase 3. (An earlier answer wrongly said
    FinBERT was Apache; only its code is.)
    *Rejected:* FinBERT-tone (no licence, and it doesn't load) and FinancialBERT
    (no licence; deleted).
18. **The Coach can tune the 80/10/10 split,** moving weight toward whichever model
    was right more often.
19. **TOM "thinks" with a Bull → Bear → Judge debate on Groq (`gpt-oss-120b`), on close calls only.**
    *Why:* this follows the TradingAgents paper (arXiv 2412.20138). We wrote our
    own code; the repo is now a different product.
    *Limits:* 3 debates per cycle, 120 calls per day, one at a time, and stop at
    the first rate limit. The Judge can only pick a side that a lens supported.
20. **Small models run on the laptop's CPU; the big reasoning model runs on Groq.**
21. **Licences are checked before anything is added.**
    *Ruled out:*
    - Moirai, which is non-commercial.
    - Llama 3.3, which has extra licence terms.
    - OpenBB and backtesting.py, which are AGPL.
    - vectorbt, which has a Commons Clause.
    - freqtrade and backtrader, which are GPL.

## 3–4 Dec 2026: Learning loop and the plan

22. **The Coach works weekly.**
    - After every trading day's close, it writes a notepad entry and changes nothing.
    - On Saturday it reviews Monday to Friday and applies the changes.
    *Why:* Akshar wanted a full week of evidence before any change.
23. **TOM's mind register (`tom/mind.py`) lists every part and what it's made to do.**
    The tab, the maps and the docs are drawn from it.
    *Why:* "make TOM know what the others are made to do".
24. **Build phases:**
    1. Fair scoring
    2. Model lab
    3. New eyes
    4. Proof and a learning brain
    5. More voices
    6. Later

    *Why this order:* honest grades first, then a safe door for new models
    (shadow mode), then the models themselves.
25. **Docs are insurance.**
    - Hand-written: GUIDE.md and DECISIONS.md.
    - Generated from the code: MAP.md and CODE_INDEX.md.
    - Every public function has a one-line description.
    - A test fails when the generated docs drift from the code.

    *Why:* so that as TOM grows, it's always possible to read what was built and why.

## 4 Dec 2026: Hosting and the brain arena

26. **TOM moves to a free cloud server (option B).** The recommendation is Oracle
    Cloud Always Free (Arm).
    *Why:* it's the only free-forever server with enough memory for the models.
    It reportedly has 12 GB now; Google, AWS and Azure offer 1 GB.
    *Risks:*
    - idle servers can be reclaimed
    - accounts have been banned without warning

    *Mitigations:* Pay-As-You-Go, and daily off-server backups of `tom_data`.
27. **A brain arena (Phase 2):**
    - Pre-trained forecasting "brains" run in shadow on the server.
    - Every brain forecasts every stock daily.
    - They're ranked against two baselines: **no change** and **buy-and-hold NIFTY**.
    - Only brains that beat both can earn a vote.

    *Why:* independent studies find off-the-shelf forecasters rarely beat "no
    change" on stock returns. They do better on volatility, and boosted trees
    trained on financial data beat them. The arena makes TOM prove it with his
    own data, instead of trusting benchmarks.
28. **Kronos-small is the first arena brain (Phase 3).**
    *Why:* it's finance-specific, pre-trained on 12B+ candlesticks from 45
    exchanges, MIT-licensed and small (24.7M).
    *In reserve:* Kronos-base/mini, Toto, Sundial, Time-MoE, Granite TTM r3, FinCast
    and CatBoost. TiRex is held until its custom licence is checked.
    *Ruled out:* the FinGPT forecaster (Llama 2 base, and too heavy for a CPU server).
29. **Brains are judged on money, not forecasts** (Akshar: "at the end a trade or
    investment, TOM's brain should work").
    - **Shadow portfolios:** every brain trades its own ₹1,00,000 shadow paper
      account, with TOM's risk guard and real costs.
    - **Ranking:** return after costs vs NIFTY, the biggest drop, and return per
      unit of risk.
    - **Diagnostics only:** forecast scores (hit rate, rank IC, calibration) only
      explain the results and never decide promotion.
    - **Promotion needs 3 months in shadow,** and the brain must:
      - beat NIFTY after costs,
      - have a drop no worse than NIFTY's, and
      - beat what it replaces.

    *Why:* a brain that forecasts well can still lose money after costs. And two
    weeks of profit is mostly luck.
30. **Add an investing brain (momentum + quality, monthly) next to the short-term trading brains.**
31. **Everything built so far is the "R2 bundle".** It stays local, with no
    commit, no push and no sending anywhere, until it ships to the platform in one go.
    - *How it's secured:* a SHA-256 manifest of every file, and a local backup
      archive outside the synced folder.
    - *See:* `R2_BUNDLE_REPORT.md`.

    *Fixes found while checking the bundle:*
    - parallel news fetches could wipe the news archive (fixed, and 243 articles restored)
    - two programs could run a cycle at once (now prevented by a lock file)
    - the laptop could sleep mid-session (the runner now keeps it awake while it runs)
    *Why:* long-horizon factors have the longest research record. Short-term price
    prediction is where most models fail.
32. **Server deployment kit (4 Dec), pulled forward from Phase 2** because TOM
    shouldn't depend on the laptop. It lives in `deploy/oracle/`.
    - Oracle's official free Arm allowance is now **2 OCPU / 12 GB**.
    - `pack.py` builds a package with no secrets. The user copies it and types the
      Groq key on the server themselves.
    - systemd timers run in India time. `preflight.py` must pass before they're enabled.
    - Only one TOM may be live: disable the laptop tasks after switching over.

    *Not yet proven on a real Arm server.*
33. **News counts events, not headlines** (4 Dec, after the ITC buy).
    - Headlines sharing most of their words are one event, dated from its first appearance.
    - Subsidiary and namesake stories keep 30% relevance (a hand-kept list).
    - "Underreaction" is measured from the close before the news broke, not just today.
    *Limit:* word overlap can miss differently worded copies of one story.
34. **One buy per stock per day,** unless confidence rises by 10 points.
35. **Paper trades pay Indian costs** (`tom/costs.py`). Brokerage, depository charge,
    slippage and the index-fund STT rate are assumptions. Trades made on the morning of 4 Dec paid none.
36. **TOM is compared with holding NIFTYBEES,** on return and biggest drop.
37. **gpt-oss-20b takes over rate-limited debate calls,** and the debate brief labels every price number.
38. **Agreed direction, not built:** about 500 liquid stocks, a points filter to about 50 deep reads,
    intraday triggers, and group debates over 2-3 stocks. Values are in `TODAY.md`.
    *Why:* Akshar: a fixed list of 17 is too narrow, and choosing should compare stocks.
39. **The server kit works on any provider** (4 Dec).
    - Oracle needs a Visa, Mastercard or Amex card, and Akshar's HDFC card is RuPay.
    - `deploy/oracle/` is now `deploy/server/`: any Ubuntu 24.04, x86 or Arm, 4 GB or more, root or normal user.
    - No provider is chosen yet. Colab, Hugging Face Spaces and GitHub Actions don't suit an unattended daily trader.
40. **TOM runs on Google Cloud since 4 Dec 2026, 15:55 IST.**
    - Server `tom`, asia-south1-a, e2-standard-2 (2 vCPU, 8 GB), Ubuntu 24.04, about US$62 a month.
    - Paid from cloud credit (since moved to AWS, 19 Dec 2026).
    - Preflight passed including Groq (cycle 62s). Timers: session Mon-Fri 09:14, review 15:45,
      Coach Sat 10:00 (Sun catch-up), backup daily 16:15.
    - **The server's `tom_data` is now the real one.** The laptop copy is frozen at 4 Dec 15:45.
      The laptop's scheduled tasks are to be disabled so only one TOM trades.
    - Akshar uploaded the package himself; nothing went to GitHub.

## 4 Dec 2026: The debate gap

41. **A close call with no successful debate never buys, and a HOLD lasts the day.**
    *Why:* before this, if a close call's debate failed (Groq error), was rate-limited,
    or the day's 120-call budget was used up, TOM's rule call stood — and a tie-break
    BUY could go through with no debate ever confirming it. That was the leak.
    - **No debate, no buy.** A contested close call (tie-break or veto) that the debate
      can't settle this cycle is forced to HOLD. Only *buys* are blocked: a protective
      SELL and the stop-loss still work, and a close call merely crowded out of this
      cycle's 3 debate slots stays eligible for a later cycle (it is not a settled hold).
    - **A HOLD lasts the day.** Once a close call resolves to HOLD — a judge's HOLD
      verdict, or a hold forced by a failed or budget-exhausted debate — TOM remembers
      it for the rest of the trading day (in `state.json` under `held_today`, with the
      newest headline time he had seen) and doesn't re-debate it. A headline newer than
      the one he held on re-opens the stock.
    - *Why not block sells too:* Akshar chose "block new buys only" — cutting risk
      should never need a debate.
    *Where:* `TomEngine._trade` and `_run_debates` in `tom/engine.py`, with the helpers
    `_is_close_call`, `_newest_news` and `_has_new_news`. The rule only applies when TOM
    has a debater (a Groq key); with no debater his rule call stands as before.

42. **TOM only tops up a holding on new evidence — a fresh event or a breakout.**
    *Why:* opening a position is one decision; mechanically adding to it every cycle on
    the same information is not. A top-up now needs either a news headline newer than the
    one TOM held when he last bought the stock, or a breakout to a new high above both the
    20-day high and his last-add level. The 10%-per-stock cap is unchanged.
    - TOM keeps a per-holding evidence baseline in `state.json` (`holdings_evidence`:
      the newest headline time and a breakout high-water mark), set on every buy and
      forgotten when the position is closed.
    - A holding TOM has no baseline for (e.g. one opened before this rule) is **seeded,
      not topped up**: he records its evidence and waits for something new.
    - *Supersedes* the earlier "one buy a day unless confidence rose 10 points" rule
      (#34), which was a cruder stand-in for "something changed", and is now across days,
      not just within one.
    - *Akshar's scope:* buys only — a protective sell is never gated.
    *Where:* `TomEngine._trade` in `tom/engine.py`, with `_evidence_now`, `_has_new_evidence`
    and `_breakout_high`.

## 6 Dec 2026: TOM's Minds (Stage 1)

43. **TOM gets a row of pre-trained "Minds" beside the two lenses — advisors, not voters.**
    *Why:* Akshar wanted to make TOM smarter by letting him see other brains' opinions,
    graded from day one, with voting weight earned only by proving themselves.
    - **Stage 1 (built):** four forecasters — Kronos-small (MIT), Chronos-2 (Apache),
      TimesFM 2.5 (Apache; 3.0 is non-commercial, so pinned to 2.5), Toto 2.0-22m (Apache) —
      run once each morning and give a per-stock up/down/unsure view with a confidence.
      Each opinion is recorded and graded by the 5-day move and shown in the tab.
    - **Observers only.** They carry no weight in any trade. **TOM always has the final say**,
      and the risk guard still checks every order. This replaces Akshar's first idea of letting
      models overrule TOM at high agreement: "all minds agree" is a loud recommendation, never a
      command. Models earn a vote only through the arena (3 months, beat NIFTY after costs).
    - **Degrades safely.** A model whose library/weights aren't installed returns "unsure", so
      the laptop and the offline tests need no downloads; the models light up on the server.
    - **Later stages (not built):** equal-weight voting for promoted forecasters; three
      trade-prediction models at half weight with an agreement bonus (still never overruling
      TOM); and a meta-brain TOM trains by watching the other brains.
    - *Model notes:* FinCast (1B) is parked — too heavy for the 8 GB CPU server. Toto 2.0-22m
      replaces the old Toto 1.0 (151M). IBM Granite TinyTimeMixer is the cheap fallback if the
      500-stock funnel outgrows the server.
    *Where:* `tom/minds.py`, `tom/mind_models.py`, `TomEngine.run_minds` and `--minds`.

## 6 Dec 2026: the three market-predictor Minds

44. **TOM gets three more "Minds" — the market predictors Akshar asked for — as a second family.**
    *Why:* alongside the four forecasters, Akshar wanted "5, 6, 7 models which predict the stock",
    with their own voting rule. Built now as the first brick of the self-learning plan, before the
    teacher-Coach and the meta-brain.
    - **The three:** Time-MoE (Maple728/TimeMoE-50M, Apache), Granite TTM
      (ibm-granite/granite-timeseries-ttm-r2, Apache, tiny and CPU-light), Sundial
      (thuml/sundial-base-128m, Apache). All permissive, all fit the 8 GB CPU server.
    - **A family tag, not a new path.** Every opinion now carries `family` =
      `forecaster` or `predictor`. The three ride the exact same safe path as the four:
      run each morning, degrade to "unsure" when uninstalled, recorded and graded by the
      5-day move, shown in the tab grouped by family.
    - **Still observers.** In Stage 1 neither family votes. The *planned* difference (phase 4)
      is the predictors voting as a bloc at **half** a forecaster's weight, with an **agreement
      bonus** when they line up — but **never an overrule**. Decision #43 stands: TOM has the
      final say, always. The register carries this as "Market predictors — half weight (planned)".
    - **Not built yet:** the half-weight vote, the agreement bonus, and the meta-brain. Those
      come after the arena proves a predictor can beat NIFTY after costs over 3 months.
    *Where:* `tom/mind_models.py` (the three adapters), `tom/minds.py` (the `family` tag,
    the 7-Mind default panel), `tom/mind.py` (register), `quest_app/tabs/tom.py` (grouped scoreboard).

## 6 Dec 2026: position limit and the three-region anchor

45. **TOM may now hold up to 11 stocks (was 6), and the anchor becomes three regions.**
    *Why:* Akshar wants more room to trade and a globally diversified anchor.
    - **Position limit 6 → 11** (`RiskLimits.max_open_positions`). A hard limit, changed in code.
      The core/anchor funds are still not counted toward it.
    - **Portfolio shape (DECIDED 6 Dec):** 10% cash · 45% TOM's own picks · **45% anchor**, and the
      anchor splits **India 20% / US 25%** — all through **India-listed ETFs, not foreign stocks**
      (ordinary NSE tickers in rupees, NSE hours). No FX, no foreign feeds, no foreign calendars.
    - **Why no third region:** researched — there is **no India-listed NSE ETF tracking Korea** (no
      KOSPI ETF here), and **Japan** exists only as Nippon India's fund-of-fund (not an NSE ticker,
      and suspended for inflows under SEBI's ~$7bn overseas cap). Hong Kong (HNGSNGBEES) was the only
      real ex-US option; Akshar chose to **drop the third region and give its 15% to the US leg**
      (US 15→25) and keep India at 20. So the anchor is two regions: India + US.
    - **The agent picks the ticker, we fix only the weights.** The 20/25 split is person-set and must
      hold, but the **specific fund in each bucket is chosen by the agent from a candidate set**, not
      hard-coded by us:
      - **US (25%):** MON100 (Nasdaq-100) *or an equivalent* — MAFANG, MASPTOP50, MONQ50.
      - **India (20%):** NIFTYBEES *or another Nifty index ETF* (which Nifty — 50, Next-50, etc. — is
        the agent's call).
      It should prefer the **lowest premium-to-NAV** in each bucket (these international ETFs trade
      ~19–22% over NAV because the ETF cap is full — a real cost on every anchor buy).
    - **The picker is TOM** (confirmed by Akshar 6 Dec — he'd said "MICHAEL" but meant TOM). TOM's
      engine chooses within each candidate set, defaulting to MON100 / NIFTYBEES. **MICHAEL is never
      involved** — it is chat-only and must never select or recommend securities (SEBI).
    - **Built (6 Dec):** `CoreSatellitePlan` is now a two-bucket anchor (`AnchorBucket` India 20% /
      US 25%, satellite 45%); `RiskGuard.anchor_orders` rebalances each bucket to its ±5 band and
      `bucket_symbol` picks the ETF TOM holds, else the first candidate with a live price (default
      MON100 / NIFTYBEES). The guard keeps all anchor candidates out of stock trading and the
      position count. (Lowest-premium selection would need an iNAV feed we don't have — later.)

## 6 Dec 2026: the Minds get a vote (advisory)

46. **The seven Minds now vote among themselves and report to TOM — as advice, never a command.**
    *Why:* Akshar: "I want the Minds to have their voting also… they report that info to TOM for
    him to go on." This extends decisions #43/#44: the Minds are no longer pure observers, but TOM
    still has the final say.
    - **The vote** (`tom/minds.tally_votes`): each **forecaster carries 1 vote**, each **predictor
      carries ½**, rising toward **1½** as the three predictors agree with one another — so a united
      predictor bloc can out-shout the forecasters. The result is one direction + a 0–1 strength,
      taken from the **morning** opinions (`votes_by_symbol`).
    - **How it reaches TOM** (`tom/agent.Tom.decide`, `MINDS_NUDGE = 0.08`): the vote shifts TOM's
      confidence by at most 8 points toward/away from the direction the **lenses already lean**, and
      can break a lens tie. Because it's capped and never changes the lenses' direction, it can **tip
      a borderline call but never flip a clear one**, and it **never starts a trade when both lenses
      hold**. TOM, the debate and the risk guard are otherwise unchanged.
    - **Still no overrule.** Decision #43 stands: even a unanimous 7-Mind vote only nudges. Shown in
      the TOM tab and written into each trade's reason in the journal.
    *Where:* `tom/minds.py` (`tally_votes`, `votes_by_symbol`, `MindsVote`), `tom/agent.py`
    (`decide(minds_vote=…)`, `_minds_nudge`), `tom/engine.py` (reads the morning vote per stock).

