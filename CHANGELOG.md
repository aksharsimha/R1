# CHANGELOG — QUEST (Quantitative Unified Equity Surveillance Tracker)

All notable changes to the QUEST portfolio system are documented here.

---

## [R2 bundle · 2026-12-03/04] — TOM paper-trading agent + news fixes

*Not yet pushed. The R2 bundle ships to the platform in one go. See `R2_BUNDLE_REPORT.md`.*

### Fixed (9 Dec) — CASHWAKE: freed cash now re-opens the buys it was blocking
- A new-name buy turned away **only** for lack of capital ("no room left under the cash limit")
  now joins a per-day **cash-waitlist**. The moment deployable cash **rises** mid-day (a holding
  exits, a sell lands), those names have their day-long sticky-hold flag cleared and are **re-read
  fresh** (lenses → debate → guard) — so the freed cash funds a still-strong name instead of a
  stale "already held" quietly masking a buy TOM still wanted. It never forces a buy and never
  touches risk. **A logical-rule gap, not a code error** — written up in `tom/BUGS.md` (CASHWAKE)
  and `tom/RULES.md` (R-1). Test: `test_freed_cash_re_opens_a_cash_blocked_hold`.

### Changed (9 Dec) — debate budget split across the day, with a high-conviction reserve
- The day's Groq debate budget is now **split at noon IST**: at most half the (non-reserve) calls
  before noon, half after, so a busy morning can no longer starve the afternoon (the "dead by
  1 PM" problem). A small **reserve** (one debate) is held back all day for the **single
  highest-conviction** contest, so a genuine slam-dunk is never turned away because a window's
  share ran out. The whole-day cap is still never exceeded; `DebateBudget` state now carries
  `morning_calls` + `reserve_calls` (old state upgrades cleanly). Rule R-2 in `tom/RULES.md`.
  Tests: `test_budget_splits_the_day_into_two_halves`, `test_highest_conviction_reserve_is_a_separate_once_a_day_pool`.
- **Reward economy is now an optional bolt-on:** `engine.py` imports `tom.rewards` / `RewardPolicy`
  defensively and falls back to the base cap when they're absent — so the engine runs identically
  with or without the reward module installed (it answers "can rewards stand alone?": yes). This
  let the fix + split + diary ship to the server now while the reward economy stays local.
- **New `tom/RULES.md`** — the home for rules the system must honour, process rules (logic-before-
  code; no server push without Akshar's go-ahead) and the runtime logical-rule registry.

### Added (9 Dec) — TOM's journal (his own voice)
- TOM now **writes a short first-person journal entry after each trading day's close**, via the
  new **`tom/diary.py`**. One Groq call (reusing the debater's existing client) reads the day's
  reviewer journal + paper account and writes 3–5 calm, in-character sentences about what *he*
  did and why. Saved to **`tom_diary.jsonl`** (one entry per day), shown on the TOM tab under
  **"TOM's journal."**
- **Strictly a voice, not a trader.** It runs after the close, **entirely off the decision path**
  — read-only, it cannot place, change or influence a single trade, and it never raises into the
  cycle (any LLM hiccup falls back to a plain facts line). No Groq key → deterministic fallback.
- **SEBI line baked into the persona:** TOM writes about his *own virtual paper trades only* —
  never advice, never a buy/sell for anyone else, never a price forecast. MICHAEL stays the
  user-facing mentor; TOM reflects on himself behind the glass. Guarded by new `DiaryTests`.

### Added (8 Dec) — TOM reward economy v1 (process → thinking budget)
- TOM now **earns next week's debate (thinking) budget from this week's process score.** The
  weekly Coach review reads the existing goals scorecard (`tom/goals.py`) and, via the new
  **`tom/rewards.py`**, turns `net = goals met − missed` into next week's Groq debate budget:
  a strong week earns up to **+30 calls/day (~+10 debates)**, always clamped to a
  **person-set band** (`RewardPolicy` in `settings.py`, baseline 151 / ceiling 181).
  Auto-expiring — a missed review falls straight back to baseline, so no lucky run ratchets
  the budget permanently.
- **Upside-only for now (cooldown deferred).** The downside (a poor week cut below baseline)
  is off — `RewardPolicy.cooldown_enabled = False`. Docking a TOM who has no new way to improve
  is a handicap, not a teacher; the stick switches back on once the strategy brain gives him a
  way to get smarter (it dips toward `floor_calls` 121 then). Forward design notes for the
  strategy-brain era are in `tom/REWARDS_ROADMAP.md`.
- **Touches only deliberation, never risk.** The reward moves the debate call budget and
  nothing else — not sizing, capital, stops or position count (those stay in `RiskLimits`,
  person-only). More thinking makes TOM more careful, so it can't become a goal-chaser (the
  danger `goals.py` warns about, which only applies when a goal moves *risk*).
- Every weekly decision is logged to a **`reward_ledger.jsonl`** with the tally and reason;
  the daily Coach note shows a **preview** of what the week is tracking toward. Behind
  `RewardPolicy.enabled` (default on). Guarded by new tests in `tests/test_tom.py`.

### Tuned (8 Dec) — TOM risk & debate knobs (person-only, in code)
- **Rotation now reaches the capital wall (CASHLOCK).** It fires when a strong watchlist
  pick is turned away by the cash floor / satellite sleeve, not only when all 11 slots are
  full, with a cost-covering margin guard (`rotation_edge_pct` = 1.5%) so a swap only
  happens when its edge beats the real round-trip fees. See `tom/BUGS.md`.
- **Debates are reserved for genuine contests.** A close call must now clear
  `MIN_CONVICTION_TO_DEBATE` (0.30) in its strongest lens to spend a (paid) Groq slot —
  weaker near-ties still never buy undebated, they just HOLD without burning a call. The
  daily Groq budget rose **120 → 151** (~50 debates) for breathing room.

### Added (8 Dec) — FYERS headless daily login
- FYERS **disabled the 15-day refresh-token API** (SEBI, error -16), so the price feed had
  silently fallen back to `nse_live`. New **`fyers_daily_login.py`** logs in headlessly each
  morning (TOTP 2FA + PIN → access token, no browser), run by a new **`tom-fyers-login`
  systemd timer at 08:30 IST** (before the 09:14 session). TOTP is computed with stdlib `hmac`
  (no new dependency, venv untouched). The PIN is tried **once** (never retried, so it can't
  lock the account). Needs `FYERS_CLIENT_ID` + `FYERS_TOTP_SECRET` in `/etc/tom.env`. The dead
  refresh path now logs the −16 clearly and backs off instead of failing silently.

### Added
- **TOM (To Optimize MICHAEL)**: a news-driven paper-trading agent with a
  ₹1,00,000 virtual account and a new **TOM** tab in Education, below MICHAEL.
  - Three news-sentiment models: DeBERTa 80%, DistilRoBERTa 10%, FinBERT 10%.
  - Classical and behavioural lenses.
  - TOM's rule call, and a Groq Bull/Bear/Judge debate on close calls.
  - Hard-coded risk guard and a core-satellite plan (60% NIFTYBEES).
  - A journaling Reviewer, and a Coach that writes a daily notepad and changes settings on Saturdays.
  - Full details: `tom/README.md`. Next steps: `tom/TODO.md`.
- **`news_sources.py`**: Google News (India) first, Yahoo as backup, with
  quote pages and duplicates filtered out.
- 99 new tests (`tests/test_tom.py`, `tests/test_news_sources.py`). 154 pass in total.

### Added (4 Dec, midday)
- Trading costs on paper trades, a TOM vs NIFTY comparison, a backup debate model,
  one buy per stock per day, and a server deployment kit (`deploy/server/`).
- News is counted per event, subsidiary stories count for less, and the price reaction
  is measured from when the news broke.

### Fixed
- **News was empty everywhere.** yfinance's Yahoo news address now returns 404
  ("YAHOO! FINANCE IS CURRENTLY DOWN!"). `news_sentiment.get_asset_sentiment`
  now uses the new chain and searches by company name. Its output format is
  unchanged, so the News tab and MICHAEL get the fix too.
- **The news archive could be wiped by parallel fetches.** Several threads wrote
  through one shared temp file, and an unreadable archive was treated as empty
  and overwritten. That lost 243 of 255 saved articles on 3 Dec.
  - The fix: a lock, a unique temp file per write, and never overwriting an unreadable file.
  - The lost articles were restored from the last commit.
- **Two programs could run TOM at once** (the scheduled runner plus the tab's
  button). A lock file now allows one cycle at a time across programs.
- **The laptop could sleep mid-session.** The session runner now asks Windows
  to stay awake only while it runs; no settings are changed.

---

## [2026-06-20] — UI Makeover: nav polish + holdings redesign

### Changed
- **Section routing now renders only the active section** (was: render-all
  then hide via `_Sink`). Fixes the "flash of all sections" on switch and makes
  each load much faster (one section's code runs, not all 8). 8 sections:
  Overview · Analytics · Projections · Insights · News · Activity · Chat · MICHAEL.
- **Smooth fade-in** (`q-page-in`) on section transitions.
- **Calendar shrunk** — fixed 36px day cells instead of `aspect-ratio:1`
  (it was filling the whole screen on desktop).
- **Holdings redesigned** — the 15-column spreadsheet is replaced with clean
  cards (name, type, qty, invested→current, P&L, risk pill, allocation bar).
  Inline **Add / Edit / Remove** (expanders) moved onto Overview, reusing the
  existing `add_asset`/`update_asset_holdings`/`remove_asset` functions.
- **Allocation donut cleaned up** — bigger hole, percentages inside slices,
  tiny-slice labels hidden (`uniformtext_mode='hide'`) to kill the overlap.

### Done in follow-up
- **News redesigned**: article cards, stock-card headers, and the summary bar
  recolored to theme tokens (bullish=accent/green, bearish=coral, neutral=muted);
  the emoji-heavy summary bar is now a clean flat stat row.
- **Removed the sidebar Portfolio Manager** (radio + 4 forms) — add/edit/remove
  now lives inline on Overview. Kept the `load_holdings` call that the rest of
  the dashboard depends on.

---

## [2026-06-20] — UI Makeover: 5-section navigation

### Changed
- **Replaced the 9 `st.tabs` with a 5-section sidebar nav**: Overview ·
  Analytics · Insights · Activity · MICHAEL. A sidebar radio drives a
  `_slot()` router that maps each old tab to a section. Inactive sections
  render into a cleared placeholder (`_Sink`) so all bodies still execute
  (side effects preserved, matching the old st.tabs behaviour) but only the
  active section is visible.
  - Overview = hero + calendar + holdings (old Portfolio Data tab)
  - Analytics = Performance + Math Engine + Projections
  - Insights = AI Recommendations + News & Sentiment
  - Activity = Transaction Ledger + Chat
  - MICHAEL = AI assistant (its own section)
- The Overview hero/calendar/risk-breakdown block is now gated to the
  Overview section.

### Still to do
- Sub-tabs within Analytics/Insights/Activity; Advanced toggle for the math;
  move Add/Remove stock inline onto Overview (still in sidebar for now).

---

## [2026-06-20] — UI Makeover: Theme-sweep (light mode everywhere)

### Changed
- **Plotly charts themed**: added `ui_theme.style_fig()` (transparent bg,
  theme font/grid/legend/hover colors, accent colorway) and applied it to all
  7 charts — fixes white chart text being invisible in light mode.
- **Swept remaining tabs to theme variables**: News, Chat, MICHAEL assistant,
  Recommendations, Projections. Removed gradient text headers, near-white inline
  text (`#e2e8f0`/`#fff`), and white-overlay card backgrounds — replaced with
  `var(--q-*)`. Light and dark now both render correctly across the app.

---

## [2026-06-20] — UI Makeover: Foundation + Overview (Phase 0–2)

### Added
- **`ui_theme.py`** — new design-system module: design tokens as CSS variables
  for two themes (calm light / refined dark), `init_theme()`, `current_theme()`,
  `theme_toggle()`, `css()`, and component helpers (`metric_card`, `pill`,
  `holding_row`, `value_hero`). Flat aesthetic, motion keyframes, respects
  `prefers-reduced-motion`.
- **Sidebar theme switch** — toggle between light and dark at runtime.

### Changed
- **Removed the old 358-line "Ultra Premium Dark Mode" CSS block** (aurora
  glow, neon) from `app.py`; replaced with `ui_theme.css()` injection.
- **Overview redesigned**: hero portfolio value + P&L with status/source pills,
  responsive stat grid (`auto-fit`), and entrance animations.
- **Holiday calendar reskinned** to follow the active theme palette (was
  hardcoded neon); flat card, no glow.

### Notes
- This is Phase 0–2 of a multi-phase makeover. Remaining: app shell/nav
  (9 tabs → 4 sections), Analytics (+Advanced math toggle), Insights, Activity.
  Other tabs still use the old inline styles until their phase lands.

---

## [2026-06-20] — Auto-Updating Holiday Calendar

### Added
- **Auto-fetched holiday calendar** (`nse_live.py`): `_HolidayCalendar` pulls
  the official NSE trading-holiday list from the holiday-master API, caches it
  to `nse_holidays.json`, and refreshes weekly. Three tiers: disk cache → live
  NSE fetch → hardcoded `NSE_HOLIDAYS_FALLBACK`. No more manual yearly edits.
  New public API: `refresh_holiday_calendar()`, `get_holiday_calendar()`.
- **Home-screen calendar widget** (`app.py`): Google-Calendar-style month grid
  under the hero cards. Month navigation (‹ ›), today ringed in green, weekends
  dimmed, holidays highlighted in red with hover tooltips (holiday name), a
  legend, and a "Next holiday" countdown. Holiday data refreshed weekly via a
  cached loader.

---

## [2026-06-20] — Tests, Persistent Cache & Decimal Display

### Added
- **Persistent price cache** (`nse_live.py`): `_PersistentPriceStore` saves the
  last-known-good price per symbol to `price_cache.json`. New `'cached'`
  fallback tier sits between yfinance and historical, so when both live
  sources are down we show the most recent real price (< 24h old) instead of
  nothing. New UI label "Last-known price (cached)".
- **Unit tests** (`tests/test_nse_live.py`): 19 tests covering the
  NSE→yfinance→cached→historical fallback chain, circuit breaker, persistent
  store (incl. expiry/reload), holiday detection, and symbol conversion.
  All mocked — no network. Run: `python -m unittest tests.test_nse_live -v`.

### Fixed
- **Decimal display**: hero cards (Current Value, Invested, P&L) and chat
  portfolio-share cards now show full paise (`:,.2f`) instead of rounding to
  the nearest rupee. ₹42,670 → ₹42,669.76.

---

## [2026-06-20] — NSE Reliability & Performance

### Added
- **NSE holiday awareness** (`nse_live.py`): `is_market_open()` and
  `get_market_status()` now treat NSE trading holidays as closed (previously
  every weekday counted as a trading day). Holidays live in the `NSE_HOLIDAYS`
  table — update it yearly.
- **Circuit breaker** (`nse_live.py`): after 5 consecutive NSE failures, live
  calls short-circuit for 180s and fall straight through to yfinance, skipping
  the retry/backoff cost on bad days. A single success resets it.

### Changed
- **Parallel batch fetch** (`risk_analyzer.py`): `batch_fetch_live_prices()`
  now fetches tickers concurrently via a thread pool instead of sequentially,
  cutting per-refresh latency from ~N×gap to roughly the slowest single call.
- Rate-limit comment in `nse_live.py` corrected to reflect the actual 0.25s gap.

### Housekeeping
- Moved one-off scripts (`fix_*`, `test_*`, `_append_michael.py`,
  `check_prices.py`) into `scratch/`. Added `*.zip` to `.gitignore`.

---

## [2026-06-20] — Real-Time NSE Data Integration

### Problem
The system relied exclusively on **yfinance** for market data, which delivers
Indian market prices with a **15–20 minute delay** from the actual exchange.
During market hours, the portfolio valuation and P&L figures were consistently
stale.

### Solution
Added **direct NSE India scraping** for real-time prices (~1–3 second delay)
during market hours, with automatic fallback to yfinance when NSE is
unavailable.

### New Files

| File | Purpose |
|------|---------|
| `nse_live.py` | NSE live price scraping module — session management, rate limiting, caching, and fallback logic |

### Modified Files

| File | What Changed |
|------|-------------|
| `risk_analyzer.py` | Added `get_current_price()` function for live price resolution (NSE → yfinance → historical). Updated `analyze_asset()` to use live prices for current valuation. Added `price_source` field to `StockReport`. Portfolio summary now includes market status and data source info. |
| `app.py` | Auto-refresh reduced from 60s → 30s. Hero section now shows a **live market status indicator** (green/red dot) and **dynamic data source label** (NSE real-time / yfinance delayed / historical). |
| `requirements.txt` | Added `pytz>=2024.1` for IST timezone handling. |

### Architecture

```
Price Resolution Order (during market hours):
  1. NSE India (nseindia.com/api/quote-equity)  →  ~1-3s delay    ✅
  2. yfinance fast_info.last_price               →  ~15-20min delay
  3. Last historical close                       →  end-of-day only

Historical metrics (volatility, beta, Sharpe, VaR, etc.):
  → Still use yfinance 2-year data (unchanged)

Mutual fund NAVs:
  → Still use api.mfapi.in (unchanged, updates once daily)
```

### UI Changes
- **Market Value card** now shows:
  - 🟢 green dot + "Market Open" during trading hours (9:15 AM – 3:30 PM IST)
  - 🔴 red dot + "Market Closed" outside trading hours
  - Data source: "Live via NSE (real-time)" / "Via yfinance (~15min delay)" / "Historical close"
- Auto-refresh interval reduced from 60s → 30s

### Technical Details — NSE Scraping

- **Session cookies**: NSE requires visiting the homepage first to obtain valid session cookies before API calls succeed.
- **Rate limiting**: Built-in throttle at ~3 requests/second to stay under NSE's radar.
- **Retry logic**: Exponential backoff on failures (up to 3 attempts).
- **Cache**: 15-second TTL cache to prevent redundant NSE hits on each Streamlit rerun.
- **Thread safety**: All session and cache operations are thread-safe via locks.

### Caveats

1. NSE scraping can occasionally be blocked by IP rate limits. The system
   falls back gracefully to yfinance when this happens.
2. NSE does not provide mutual fund NAVs — MF prices still update once daily.
3. Market hours detection does not account for NSE holidays (treats them as
   regular weekdays).
4. ETFs and equities both use the same NSE quote-equity endpoint.

---

## [Pre-2026-06-20] — Initial System

Original QUEST system with:
- yfinance for all equity/ETF data (~15-20min delayed)
- api.mfapi.in for mutual fund NAVs
- GOLDBEES.NS as digital gold proxy
- Streamlit dashboard with 60s auto-refresh
- Firebase authentication and sync
- News sentiment analysis via yfinance + NewsAPI
- Adaptive risk engine with EWMA
- Chat system and portfolio ledger
- PDF report generation
