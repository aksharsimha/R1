"""TOM's mind: a register of every part, model, rule and resource, and what each is made to do.

This is how TOM "knows" his own parts. Each entry says which part of his mind
it belongs to (and which group within that part), its job in one sentence, its
status, size, licence, where it runs and where it comes from. The TOM tab and
the mind map are drawn from this register, and ``tests/test_tom.py`` checks that
the built entries match the real code.

Statuses:
    built    — in the code and running
    next     — chosen, to be built next
    later    — planned for after the "next" items
    optional — a good candidate kept in reserve
    avoided  — looked at and ruled out (the job says why)

Adding a model: add an entry with ``status="next"``. It becomes ``"built"`` only
when the code uses it, and then it goes through the Model lab's shadow test
before it counts in a decision.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

BUILT, NEXT, LATER, OPTIONAL, AVOIDED = "built", "next", "later", "optional", "avoided"
STATUSES = (BUILT, NEXT, LATER, OPTIONAL, AVOIDED)

DATA = "Data"
CLASSICAL = "Classical lens"
BEHAVIOURAL = "Behavioural lens"
BRAINS = "Trade brains"
MINDS = "TOM's Minds"
DECIDE = "TOM decides"
SAFETY = "Safety"
RUNNING = "Account and running"
REVIEWER = "Reviewer"
COACH = "Coach"
LAB = "Model lab"
TOOLS = "Tools and services"
CANDIDATES = "Candidates in reserve"
RULED_OUT = "Ruled out"

PARTS = (DATA, CLASSICAL, BEHAVIOURAL, BRAINS, MINDS, DECIDE, SAFETY, RUNNING, REVIEWER, COACH, LAB,
         TOOLS, CANDIDATES, RULED_OUT)


@dataclass(frozen=True)
class MindEntry:
    """One part of TOM's mind: its job, status, phase and source."""
    name: str
    part: str
    group: str                     # sub-branch within the part
    job: str                       # what it's made to do (for ruled-out items: why not)
    status: str
    source: str = ""               # Hugging Face id, GitHub repo, data feed or our own file
    params_m: Optional[float] = None   # millions of parameters, for AI models
    licence: str = ""
    runs_on: str = "laptop"        # laptop / Groq cloud / internet / Windows
    phase: Optional[int] = None    # build phase: 0 = built today; None for optional / ruled out


@dataclass(frozen=True)
class Phase:
    """One build phase: what it's for and when it counts as done."""
    number: int
    title: str
    goal: str
    done_when: str


# The build order. Each phase makes the next one trustworthy:
# fair scoring first, then a safe way to add models, then the models themselves.
PHASES: tuple[Phase, ...] = (
    Phase(0, "Today", "TOM trades on paper with two lenses, three news models, a debate, a risk guard and a weekly Coach.",
          "Built and tested (4 Dec 2026)."),
    Phase(1, "Fair scoring", "Make TOM's grades honest: real trading costs, a NIFTY benchmark, a daily schedule and a debate backup.",
          "Every trade pays Indian costs, the tab shows TOM vs NIFTY, TOM runs every trading day, and a rate limit never stops a debate."),
    Phase(2, "Model lab", "A safe door for new models: shadow portfolios where every brain trades its own "
          "paper money, a profit-based arena with baselines to beat, a promotion rule and calibration.",
          "Each brain runs its own paper portfolio with costs; a brain joins TOM only if, over 3 months, it "
          "beats NIFTY after costs with no worse a drop than NIFTY's, and beats what it replaces."),
    Phase(3, "New eyes", "New models enter through the lab: a better news checker, event labels, meaning-based relevance, a price forecaster and the crowd signals built on them.",
          "All Phase 3 models have passed shadow mode; FinBERT is retired (licence)."),
    Phase(4, "Proof and a learning brain", "Qlib backtests on years of NSE data, the ML trade scorer, replay-before-change for the Coach, and the weighted vote of all brains.",
          "Walk-forward results with costs exist, and the ML scorer has earned a vote through the lab."),
    Phase(5, "More voices and reporting", "Investor voices in the debate, a weekly plain-English report, and TOM on the leaderboard.",
          "Students can see TOM on the leaderboard (after the close, 'not advice' label)."),
    Phase(6, "Later", "A second forecaster, an RL challenger and a learning Coach.",
          "Only after months of graded paper trading."),
)

PHASE_OF: dict[str, int] = {
    # Phase 1: fair scoring
    "Daily schedule": 1,
    # Phase 2: model lab
    "Shadow mode": 2, "Promotion rule": 2, "Calibration": 2, "scikit-learn": 2,
    "Brain arena leaderboard": 2, "No-change baseline": 2, "Buy-and-hold NIFTY baseline": 2,
    "Shadow portfolios": 2, "Forecast diagnostics": 2,
    # Phase 3: new eyes
    "Kronos-small": 3, "RoBERTa-large financial news": 3, "DeBERTa-v3 zero-shot": 3, "bge-small-en-v1.5": 3, "Chronos-2": 3,
    "Mind: Kronos-small": 3, "Mind: Chronos-2": 3, "Mind: TimesFM 2.5": 3, "Mind: Toto 2.0 (22m)": 3,
    "Mind: Time-MoE": 3, "Mind: Granite TTM": 3, "Mind: Sundial": 3,
    "chronos-forecasting": 3, "Market news": 3, "News surprise": 3, "Fear gauge": 3, "Market mood": 3,
    # Phase 4: proof and a learning brain
    "Qlib": 4, "LightGBM": 4, "ML trade scorer": 4, "Investing brain: momentum + quality": 4, "Walk-forward backtests": 4, "Replay before changing": 4,
    "Weighted vote": 4, "Market predictors — half weight (planned)": 4,
    # Phase 5: more voices and reporting
    "Investor voices": 5, "Weekly report": 5, "Leaderboard entry": 5,
    # Phase 6: later
    "TimesFM 2.5": 6, "RL challenger": 6, "Learning Coach": 6,
}


def _e(name, part, group, job, status, source="", params_m=None, licence="", runs_on="laptop"):
    return MindEntry(name, part, group, job, status, source, params_m, licence, runs_on)


REGISTER: tuple[MindEntry, ...] = (
    # ── Data ──────────────────────────────────────────────────────────────
    _e("FYERS live feed", DATA, "Prices", "First choice for live Indian prices (needs a daily login)", BUILT,
       "fyers_feed.py", runs_on="internet"),
    _e("NSE website fallback", DATA, "Prices", "Backup Indian prices when FYERS isn't logged in", BUILT,
       "nse_live.py", runs_on="internet"),
    _e("Yahoo Finance prices", DATA, "Prices", "Last-resort prices and 6 months of daily history", BUILT,
       "yfinance (ranaroussi/yfinance)", licence="Apache-2.0", runs_on="internet"),
    _e("NIFTY 50 day move", DATA, "Prices", "Overall market mood input for the herding check", BUILT,
       "nse_live.get_realtime_index_quotes · yfinance ^NSEI", runs_on="internet"),
    _e("NSE holiday calendar", DATA, "Prices", "Tells TOM which days are trading days", BUILT,
       "nse_holidays.json · tom/market_calendar.py"),
    _e("Google News RSS (India)", DATA, "News", "First news source: per-company headlines from Indian publishers", BUILT,
       "news.google.com/rss · news_sources.py", runs_on="internet"),
    _e("Yahoo Finance news", DATA, "News", "Backup news source (first for US stocks)", BUILT,
       "yfinance · news_sources.py", runs_on="internet"),
    _e("News filters", DATA, "News", "Drops quote, prediction and option-chain pages and duplicate stories", BUILT,
       "news_sources._NOT_NEWS"),
    _e("Press names", DATA, "News", "Searches under names the press uses, e.g. 'Sun Pharma'", BUILT,
       "news_sources.BRAND_NAMES"),
    _e("One event counts once", DATA, "News", "Headlines about the same event are merged; subsidiary and namesake stories count for less",
       BUILT, "tom/events.py"),
    _e("Relevance score", DATA, "News", "0–100 score for how clearly a story is about the stock", BUILT,
       "news_sentiment.calculate_connection_score"),
    _e("Market news", DATA, "News", "Market-wide headlines for the overall mood", NEXT,
       "ET · Moneycontrol · Business Standard RSS", runs_on="internet"),

    # ── Stock funnel ──────────────────────────────────────────────────────
    _e("Stock funnel (points filter)", DATA, "Stock funnel",
       "Ranks the liquid list on trend, 20-day breakout, strength vs NIFTY, RSI and volume; saves the day's watchlist (top 30)",
       BUILT, "tom/stock_filter.py · tom/engine.run_filter"),
    _e("NSE full list and volume feed", DATA, "Stock funnel",
       "One security-wise bhavcopy a day, accumulated into ~70 sessions of closes, volume and traded value for the whole market",
       BUILT, "tom/nse_universe.py"),
    _e("Liquidity filter", DATA, "Stock funnel",
       "Cuts the full ~2,300 NSE list to ~500 by traded value, EQ-only, above a price/turnover floor, minus ASM/GSM",
       BUILT, "tom/stock_filter.liquid_universe"),
    _e("Fallback history feed", DATA, "Stock funnel",
       "Daily closes + volume for the ~180-name pool from Yahoo, kept on disk, so the funnel still ranks when NSE is down",
       BUILT, "tom/history_feed.py"),
    _e("Event points", DATA, "Stock funnel",
       "Scored news events (15 of 100): the funnel's top ~60 get a news read and are re-ranked to the final 30",
       BUILT, "tom/stock_filter.news_event_score · tom/engine._apply_event_points"),

    # ── Classical lens ────────────────────────────────────────────────────
    _e("DeBERTa-v3 financial news", CLASSICAL, "News models", "Main news reader: scores each headline −1 to +1 (80%)",
       BUILT, "mrm8488/deberta-v3-ft-financial-news-sentiment-analysis", 142, "MIT"),
    _e("DistilRoBERTa financial news", CLASSICAL, "News models", "Checker: second opinion on every headline (10%)",
       BUILT, "mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis", 82, "Apache-2.0"),
    _e("FinBERT", CLASSICAL, "News models", "Checker: third opinion on every headline (10%); non-commercial",
       BUILT, "ProsusAI/finbert", 109, "CC BY-NC-SA 4.0"),
    _e("Model agreement check", CLASSICAL, "News models", "Cuts confidence when the three news models disagree",
       BUILT, "tom/lenses.sentiment_check"),
    _e("80/10/10 weights", CLASSICAL, "News models", "How much each news model counts; tuned by the Coach",
       BUILT, "tom/settings.py (sentiment_*)"),
    _e("RoBERTa-large financial news", CLASSICAL, "News models", "Stronger checker that replaces FinBERT",
       NEXT, "Jean-Baptiste/roberta-large-financial-news-sentiment-en", 355, "MIT"),
    _e("DeBERTa-v3 zero-shot", CLASSICAL, "News understanding", "Labels the event: results, deal, regulator, management, order win",
       NEXT, "MoritzLaurer/deberta-v3-base-zeroshot-v2.0", 184, "MIT"),
    _e("bge-small-en-v1.5", CLASSICAL, "News understanding", "Judges by meaning whether a story is about the stock",
       NEXT, "BAAI/bge-small-en-v1.5", 33, "MIT"),
    _e("20/50-day trend", CLASSICAL, "Price rules", "Uptrend when the 20-day average is above the 50-day",
       BUILT, "tom/strategies.moving_average_trend"),
    _e("20-day breakout", CLASSICAL, "Price rules", "Buy a new 20-day high, sell a new 20-day low",
       BUILT, "tom/strategies.breakout"),
    _e("Short-term trend", CLASSICAL, "Price rules", "Price vs its 20-day average and its 5-day change",
       BUILT, "tom/lenses.ClassicalLens"),
    _e("Chronos-2", CLASSICAL, "Forecast", "Forecasts the likely price range for the next 5 days",
       NEXT, "amazon/chronos-2", 119, "Apache-2.0"),

    # ── Behavioural lens ──────────────────────────────────────────────────
    _e("Overreaction fade", BEHAVIOURAL, "Crowd rules", "Leans against a 4%+ one-day move",
       BUILT, "tom/lenses.BehaviouralLens"),
    _e("Underreaction drift", BEHAVIOURAL, "Crowd rules", "Follows strong news the price hasn't followed",
       BUILT, "tom/lenses.BehaviouralLens"),
    _e("RSI panic / euphoria", BEHAVIOURAL, "Crowd rules", "Buy under RSI 30 (panic), sell over RSI 70 (euphoria)",
       BUILT, "tom/strategies.rsi_extremes"),
    _e("Herding check", BEHAVIOURAL, "Crowd rules", "Cuts confidence by 30% when NIFTY moves 1.5%+",
       BUILT, "tom/lenses.BehaviouralLens"),
    _e("News surprise", BEHAVIOURAL, "Crowd signals", "Compares the event and its sentiment with the actual price move",
       NEXT, "event labeller + news models"),
    _e("Fear gauge", BEHAVIOURAL, "Crowd signals", "Reads market nerves from how wide Chronos-2's range is",
       NEXT, "amazon/chronos-2"),
    _e("Market mood", BEHAVIOURAL, "Crowd signals", "Sentiment of market-wide headlines",
       NEXT, "news models on market news"),
    _e("TimesFM 2.5", BEHAVIOURAL, "Crowd signals", "Second forecaster to cross-check Chronos-2",
       LATER, "google/timesfm-2.5-200m-pytorch", 231, "Apache-2.0"),

    # ── Trade brains ──────────────────────────────────────────────────────
    _e("Confirm / veto / tie-break", BRAINS, "Rule brain", "Turns the two lenses into one rule-based call",
       BUILT, "tom/agent.Tom.decide"),
    _e("Abstain rule", BRAINS, "Rule brain", "A lens with no opinion sits out instead of blocking",
       BUILT, "tom/agent.py"),
    _e("Bull researcher", BRAINS, "Debate", "Argues the case for buying on close calls",
       BUILT, "openai/gpt-oss-120b", 116_829, "Apache-2.0", "Groq cloud"),
    _e("Bear researcher", BRAINS, "Debate", "Argues back against the Bull",
       BUILT, "openai/gpt-oss-120b", 116_829, "Apache-2.0", "Groq cloud"),
    _e("Judge", BRAINS, "Debate", "Weighs both sides and returns BUY, SELL or HOLD with a confidence",
       BUILT, "openai/gpt-oss-120b", 116_829, "Apache-2.0", "Groq cloud"),
    _e("TradingAgents design", BRAINS, "Debate", "The paper the Bull/Bear/Judge debate is modelled on (no code used)",
       BUILT, "TauricResearch/TradingAgents · arXiv 2412.20138", licence="Apache-2.0"),
    _e("Debate limits", BRAINS, "Debate", "3 debates per cycle, 120 Groq calls per day, stop at a rate limit",
       BUILT, "tom/debate.py"),
    _e("Backup debater: gpt-oss-20b", BRAINS, "Debate", "Takes over when the big model hits its rate limit",
       BUILT, "openai/gpt-oss-20b", 20_915, "Apache-2.0", "Groq cloud"),
    _e("Investor voices", BRAINS, "Debate", "Value, growth and sentiment investors join the debate",
       NEXT, "virattt/ai-hedge-fund (idea)", licence="MIT", runs_on="Groq cloud"),
    _e("ML trade scorer", BRAINS, "Learned brains", "Learns from years of NSE prices: the chance a stock beats NIFTY in 5 days",
       NEXT, "LightGBM via microsoft/qlib", licence="MIT"),
    _e("RL challenger", BRAINS, "Learned brains", "Learns to trade by trial on paper; shadow only until proven",
       LATER, "AI4Finance-Foundation/FinRL", licence="MIT"),
    _e("CatBoost scorer", BRAINS, "Learned brains",
       "Second boosted-tree brain; studies find boosted trees beat off-the-shelf forecasters on returns",
       OPTIONAL, "catboost/catboost", licence="Apache-2.0"),
    _e("Investing brain: momentum + quality", BRAINS, "Investing brains",
       "Monthly picks: stocks with strong 12-month momentum and solid quality; the long-horizon factors "
       "with the longest research record",
       NEXT, "tom/ (Qlib factors)", licence="MIT"),
    # Pre-trained "brains": already trained on big datasets, so they forecast without training on our data.
    # They enter the brain arena in shadow mode and must beat the baselines before they get a vote.
    _e("Kronos-small", BRAINS, "Arena: pre-trained forecasters",
       "Finance-specific forecaster pre-trained on 12B+ candlesticks from 45 exchanges; predicts the next days' prices",
       NEXT, "NeoQuasar/Kronos-small", 24.7, "MIT"),
    _e("Kronos-base", BRAINS, "Arena: pre-trained forecasters", "Bigger Kronos; joins if Kronos-small earns its place",
       OPTIONAL, "NeoQuasar/Kronos-base", 102.3, "MIT"),
    _e("Kronos-mini", BRAINS, "Arena: pre-trained forecasters", "Tiny Kronos with a long memory (2,048 candles)",
       OPTIONAL, "NeoQuasar/Kronos-mini", 4.1, "MIT"),
    _e("Toto Open Base 1.0", BRAINS, "Arena: pre-trained forecasters", "General forecaster from Datadog; a cross-check",
       OPTIONAL, "Datadog/Toto-Open-Base-1.0", 151.3, "Apache-2.0"),
    _e("Sundial base", BRAINS, "Arena: pre-trained forecasters", "General forecaster from Tsinghua (THUML)",
       OPTIONAL, "thuml/sundial-base-128m", 128.3, "Apache-2.0"),
    _e("Time-MoE 50M", BRAINS, "Arena: pre-trained forecasters", "Mixture-of-experts forecaster",
       OPTIONAL, "Maple728/TimeMoE-50M", 113.4, "Apache-2.0"),
    _e("Granite TTM r3", BRAINS, "Arena: pre-trained forecasters",
       "Tiny IBM forecaster; studies show TTM is useful for volatility, a fit for the fear gauge",
       OPTIONAL, "ibm-granite/granite-timeseries-ttm-r3", 1.4, "Apache-2.0"),
    _e("FinCast", BRAINS, "Arena: pre-trained forecasters", "Finance-specific forecaster; new and not yet proven",
       OPTIONAL, "Vincent05R/FinCast", licence="Apache-2.0"),
    _e("TiRex", BRAINS, "Arena: pre-trained forecasters",
       "Near the top of forecasting benchmarks; its custom licence must be checked before use",
       OPTIONAL, "NX-AI/TiRex", licence="NXAI custom (check)"),

    # ── TOM's Minds (Stage 1: advisors beside the lenses, graded, no vote yet) ─
    _e("Minds panel", MINDS, "Layer", "Runs the Minds (forecasters + market predictors) once each morning; each gives up/down/unsure + confidence",
       BUILT, "tom/minds.py · tom/engine.run_minds"),
    _e("Minds journal and scoreboard", MINDS, "Layer",
       "Records every opinion and grades it by the 5-day move; shows each Mind's hit rate", BUILT, "tom/minds.py"),
    _e("Observers only (Stage 1)", MINDS, "Layer",
       "The Minds are shown and graded but carry no weight; TOM keeps the final say and the guard still checks every order",
       BUILT, "tom/engine.py"),
    _e("Mind: Kronos-small", MINDS, "Forecasters", "Finance candlestick forecaster; its 5-day up/down view",
       NEXT, "NeoQuasar/Kronos-small", 24.7, "MIT", runs_on="internet"),
    _e("Mind: Chronos-2", MINDS, "Forecasters", "General zero-shot forecaster; a 5-day up/down view",
       NEXT, "amazon/chronos-2", 120, "Apache-2.0", runs_on="internet"),
    _e("Mind: TimesFM 2.5", MINDS, "Forecasters", "General forecaster, leads GIFT-Eval; pin 2.5 (3.0 weights are non-commercial)",
       NEXT, "google/timesfm-2.5-200m-pytorch", 200, "Apache-2.0", runs_on="internet"),
    _e("Mind: Toto 2.0 (22m)", MINDS, "Forecasters", "Tiny general forecaster from Datadog; an independent cross-check",
       NEXT, "Datadog/Toto-2.0-22m", 21.9, "Apache-2.0", runs_on="internet"),
    _e("Mind: Time-MoE", MINDS, "Market predictors", "Mixture-of-experts time model; its 5-day up/down view",
       NEXT, "Maple728/TimeMoE-50M", 50, "Apache-2.0", runs_on="internet"),
    _e("Mind: Granite TTM", MINDS, "Market predictors", "IBM's tiny time-mixer; its 5-day up/down view",
       NEXT, "ibm-granite/granite-timeseries-ttm-r2", 5, "Apache-2.0", runs_on="internet"),
    _e("Mind: Sundial", MINDS, "Market predictors", "Generative time-series model; its 5-day up/down view",
       NEXT, "thuml/sundial-base-128m", 128, "Apache-2.0", runs_on="internet"),
    _e("Market predictors — half weight (planned)", MINDS, "Market predictors",
       "The three predictors will later vote as a bloc at half the forecasters' weight, with an agreement bonus; they never overrule TOM",
       NEXT, "tom/minds.py"),

    # ── TOM decides ───────────────────────────────────────────────────────
    _e("55% confidence bar", DECIDE, "Final say", "TOM only trades above his confidence bar (Coach-tuned)",
       BUILT, "tom/settings.min_confidence"),
    _e("Side check", DECIDE, "Final say", "Acts only on a BUY/SELL that at least one lens supported",
       BUILT, "tom/agent.consider_debate"),
    _e("Sizing", DECIDE, "Final say", "Buy size = 8% of the portfolio × confidence",
       BUILT, "tom/agent._size"),
    _e("Weighted vote", DECIDE, "Final say", "Combines all brains, each weighted by its track record",
       NEXT, "tom/agent.py"),

    # ── Safety ────────────────────────────────────────────────────────────
    _e("Daily loss limit 2%", SAFETY, "Risk guard", "Stops new buys after losing 2% in a day",
       BUILT, "tom/settings.RiskLimits"),
    _e("10% per stock", SAFETY, "Risk guard", "No stock may exceed 10% of the portfolio",
       BUILT, "tom/settings.RiskLimits"),
    _e("15% stop-loss", SAFETY, "Risk guard", "Sells a holding that falls 15% below its average cost (was 5%; changed 14 Dec)",
       BUILT, "tom/risk_guard.stop_loss_exits"),
    _e("11 positions max", SAFETY, "Risk guard", "At most 11 stocks at once (anchor ETFs aren't counted)",
       BUILT, "tom/settings.RiskLimits"),
    _e("10% cash floor", SAFETY, "Risk guard", "Always keeps 10% of the portfolio in cash",
       BUILT, "tom/settings.RiskLimits"),
    _e("No short-selling", SAFETY, "Risk guard", "A SELL only exits a stock TOM holds",
       BUILT, "tom/risk_guard.check_sell"),
    _e("Anchor: India 20% + US 25%", SAFETY, "Core-satellite plan",
       "Index ETFs held as the anchor (India + US); never traded by the lenses; TOM picks the fund",
       BUILT, "tom/settings.CoreSatellitePlan"),
    _e("Anchor rebalancing ±5", SAFETY, "Core-satellite plan", "Tops up or trims each anchor bucket only outside its ±5 band",
       BUILT, "tom/risk_guard.anchor_orders"),
    _e("Satellite: up to 45%", SAFETY, "Core-satellite plan", "The share TOM may put into his own stock picks",
       BUILT, "tom/settings.CoreSatellitePlan"),

    # ── Account and running ───────────────────────────────────────────────
    _e("Paper account ₹1,00,000", RUNNING, "Account", "TOM's own virtual money, no SIP top-ups",
       BUILT, "virtual_trading.py · tom_data/users/tom"),
    _e("Leaderboard entry", RUNNING, "Account", "Students try to beat TOM; trades shown after the close",
       NEXT, "quest_app/tabs/leaderboard.py"),
    _e("Cycle engine", RUNNING, "Running", "Runs one full cycle: data, lenses, brains, guard, trade, journal",
       BUILT, "tom/engine.TomEngine"),
    _e("Session runner", RUNNING, "Running", "A cycle every 15 minutes until a set time",
       BUILT, "python -m tom --loop"),
    _e("Fri session 9:10–12:30", RUNNING, "Schedule", "First live paper-trading session",
       BUILT, "Windows task 'QUEST TOM session'", runs_on="Windows"),
    _e("Fri daily review 15:45", RUNNING, "Schedule", "Fills outcomes and writes the Coach's note",
       BUILT, "Windows task 'QUEST TOM daily review'", runs_on="Windows"),
    _e("Sat Coach review 10:00", RUNNING, "Schedule", "The Coach's weekly review and changes",
       BUILT, "Windows task 'QUEST TOM weekly coach'", runs_on="Windows"),
    _e("Daily schedule", RUNNING, "Schedule", "Every trading day, later as an Azure cron job",
       NEXT, "Task Scheduler / Azure"),
    _e("Server kit", RUNNING, "Running", "Setup, schedules, checks and backups to run TOM on any Ubuntu server",
       BUILT, "deploy/server/ · running on Google Cloud since 4 Dec 2026"),
    _e("TOM tab", RUNNING, "In the app", "Education → TOM: account, mind, journal, Coach, settings",
       BUILT, "quest_app/tabs/tom.py"),

    # ── Reviewer ──────────────────────────────────────────────────────────
    _e("Journal", REVIEWER, "Records", "What TOM saw, each lens and model, the debate and the order",
       BUILT, "tom/reviewer.py · tom_data/journal.jsonl"),
    _e("Outcomes 1/5/20 days", REVIEWER, "Records", "Fills in how each call turned out",
       BUILT, "tom/reviewer.fill_outcomes"),
    _e("Loss categories", REVIEWER, "Records", "Labels losses: bad luck, bad signal or bad judgement",
       BUILT, "tom/reviewer.classify_loss"),
    _e("Trading costs", REVIEWER, "Fairness", "Brokerage, STT, GST, stamp duty and slippage on every trade",
       BUILT, "tom/costs.py"),
    _e("NIFTY comparison", REVIEWER, "Fairness", "Measures TOM against simply holding the NIFTY 50",
       BUILT, "tom/performance.py"),

    # ── Coach ─────────────────────────────────────────────────────────────
    _e("Daily notepad", COACH, "Rhythm", "After each close: grades and writes what it would change",
       BUILT, "tom/coach.write_note · coach_notepad.jsonl"),
    _e("Saturday review", COACH, "Rhythm", "Reviews Mon–Fri and applies the changes",
       BUILT, "tom/coach.weekly_review"),
    _e("Lens trust tuning", COACH, "What it changes", "Moves trust toward the more accurate lens",
       BUILT, "tom/coach._reweight_lenses"),
    _e("Confidence bar tuning", COACH, "What it changes", "Raises or lowers TOM's 55% bar from his hit rate",
       BUILT, "tom/coach._adjust_confidence_bar"),
    _e("80/10/10 tuning", COACH, "What it changes", "Moves weight toward the most accurate news model",
       BUILT, "tom/coach._reweight_sentiment_models"),
    _e("Settings versions", COACH, "What it changes", "Every change saved with its reason; can be rolled back",
       BUILT, "tom/settings.SettingsStore · settings.json"),
    _e("Replay before changing", COACH, "Tools", "Replays the week with proposed settings first",
       NEXT, "microsoft/qlib", licence="MIT"),
    _e("Calibration", COACH, "Tools", "Makes '90% sure' mean right 90% of the time",
       NEXT, "scikit-learn", licence="BSD-3"),
    _e("Weekly report", COACH, "Tools", "Plain-English summary of TOM's week",
       NEXT, "openai/gpt-oss-120b", runs_on="Groq cloud"),
    _e("Learning Coach", COACH, "Tools", "Learns which settings work, inside the same bounds",
       LATER, "AI4Finance-Foundation/FinRL", licence="MIT"),

    # ── Model lab ─────────────────────────────────────────────────────────
    _e("Automated tests", LAB, "Checks", "Every part of TOM checked offline in seconds",
       BUILT, "tests/test_tom.py · tests/test_news_sources.py"),
    _e("Mind register", LAB, "Checks", "This list: what every part is made to do",
       BUILT, "tom/mind.py"),
    _e("Shadow mode", LAB, "New models", "New models trade only a shadow paper account for 3 months; never TOM's",
       NEXT, "tom/"),
    _e("Promotion rule", LAB, "New models",
       "Joins only if, after costs, it beats NIFTY, the no-change baseline and what it would replace",
       NEXT, "tom/"),
    _e("Walk-forward backtests", LAB, "Checks", "Tests TOM's rules on years of NSE data, with costs",
       NEXT, "microsoft/qlib", licence="MIT"),
    _e("Shadow portfolios", LAB, "Brain arena",
       "Each brain trades its own ₹1,00,000 paper account from its signals, with TOM's risk guard and real costs",
       NEXT, "tom/ (on the cloud server)"),
    _e("Brain arena leaderboard", LAB, "Brain arena",
       "Ranks brains by what they'd actually earn: return after costs vs NIFTY, biggest drop, return per unit of risk",
       NEXT, "tom/ (on the cloud server)"),
    _e("Forecast diagnostics", LAB, "Brain arena",
       "Hit rate, rank IC and calibration explain *why* a brain earns or loses; they never decide promotion",
       NEXT, "tom/"),
    _e("No-change baseline", LAB, "Brain arena",
       "Predicts 'no change'. Research shows most forecasters barely beat it on returns, so every brain must",
       NEXT, "tom/"),
    _e("Buy-and-hold NIFTY baseline", LAB, "Brain arena", "What simply holding the NIFTY 50 earns; TOM must beat it too",
       NEXT, "tom/"),

    # ── Tools and services ────────────────────────────────────────────────
    _e("transformers", TOOLS, "Libraries", "Downloads and runs the Hugging Face news models",
       BUILT, "huggingface/transformers", licence="Apache-2.0"),
    _e("PyTorch (CPU)", TOOLS, "Libraries", "Does the maths for the news models on the laptop CPU",
       BUILT, "pytorch/pytorch", licence="BSD-3"),
    _e("Hugging Face Hub", TOOLS, "Services", "Where the news models are downloaded from (cached locally)",
       BUILT, "huggingface.co", runs_on="internet"),
    _e("Groq API", TOOLS, "Services", "Runs the big reasoning model for the debate (your key)",
       BUILT, "api.groq.com", runs_on="Groq cloud"),
    _e("LightGBM", TOOLS, "Libraries", "The learning engine behind the ML trade scorer",
       NEXT, "microsoft/LightGBM", licence="MIT"),
    _e("scikit-learn", TOOLS, "Libraries", "Calibration and evaluation for the Coach",
       NEXT, "scikit-learn/scikit-learn", licence="BSD-3"),
    _e("Qlib", TOOLS, "Libraries", "Backtesting, factors and the ML trade scorer",
       NEXT, "microsoft/qlib", licence="MIT"),
    _e("chronos-forecasting", TOOLS, "Libraries", "Runs the Chronos-2 forecast model",
       NEXT, "amazon-science/chronos-forecasting", licence="Apache-2.0"),

    # ── Candidates in reserve ─────────────────────────────────────────────
    _e("NOSIBLE financial-sentiment v1.2", CANDIDATES, "News models", "Newest Qwen3-based checker; slow on CPU",
       OPTIONAL, "NOSIBLE/financial-sentiment-v1.2-base", 596, "Apache-2.0"),
    _e("RoBERTa-large sentiment (soleimanian)", CANDIDATES, "News models", "Alternative large checker",
       OPTIONAL, "soleimanian/financial-roberta-large-sentiment", 355, "Apache-2.0"),
    _e("FinTwitBERT", CANDIDATES, "News models", "Trained on tweets, not news",
       OPTIONAL, "StephanAkkerman/FinTwitBERT-sentiment", 110, "MIT"),
    _e("Chronos-Bolt small", CANDIDATES, "Forecasters", "Fast light forecaster if the laptop struggles",
       OPTIONAL, "amazon/chronos-bolt-small", 48, "Apache-2.0"),
    _e("Chronos-Bolt base", CANDIDATES, "Forecasters", "Middle-size forecaster",
       OPTIONAL, "amazon/chronos-bolt-base", 205, "Apache-2.0"),
    _e("TimesFM 2.0", CANDIDATES, "Forecasters", "Older, bigger TimesFM",
       OPTIONAL, "google/timesfm-2.0-500m-pytorch", 499, "Apache-2.0"),
    _e("Granite TTM r2", CANDIDATES, "Forecasters", "Tiny forecaster, good for backtests",
       OPTIONAL, "ibm-granite/granite-timeseries-ttm-r2", 1, "Apache-2.0"),
    _e("BART-large MNLI", CANDIDATES, "News understanding", "Older, bigger event labeller",
       OPTIONAL, "facebook/bart-large-mnli", 407, "MIT"),
    _e("BERT NER", CANDIDATES, "News understanding", "Spots which companies a story names",
       OPTIONAL, "dslim/bert-base-NER", 108, "MIT"),
    _e("Qwen3-32B", CANDIDATES, "Reasoning", "Second judge from a different model family",
       OPTIONAL, "Qwen/Qwen3-32B", 32_762, "Apache-2.0", "Groq cloud"),
    _e("Phi-4", CANDIDATES, "Reasoning", "Could debate offline on the laptop; slow",
       OPTIONAL, "microsoft/phi-4", 14_660, "MIT"),
    _e("FinGPT", CANDIDATES, "Reasoning", "Recipes to train our own Indian-news model one day",
       OPTIONAL, "AI4Finance-Foundation/FinGPT", licence="MIT"),

    # ── Ruled out ─────────────────────────────────────────────────────────
    _e("Moirai 2.0", RULED_OUT, "Licence problems", "Non-commercial licence blocks paid QUEST",
       AVOIDED, "Salesforce/moirai-2.0-R-small", 11, "CC BY-NC 4.0"),
    _e("Llama 3.3 70B", RULED_OUT, "Licence problems", "Extra licence terms; others do the job",
       AVOIDED, "meta-llama/Llama-3.3-70B-Instruct", 70_554, "Llama 3.3"),
    _e("FinBERT-tone", RULED_OUT, "Licence problems", "No licence, and it won't load in transformers 5",
       AVOIDED, "yiyanghkust/finbert-tone", 110),
    _e("FinancialBERT", RULED_OUT, "Licence problems", "No licence, so no right to use it (deleted)",
       AVOIDED, "ahmedrachid/FinancialBERT-Sentiment-Analysis", 110),
    _e("OpenBB", RULED_OUT, "Copyleft code", "AGPL could force QUEST to publish its own code",
       AVOIDED, "OpenBB-finance/OpenBB", licence="AGPL-3.0"),
    _e("backtesting.py", RULED_OUT, "Copyleft code", "AGPL could force QUEST to publish its own code",
       AVOIDED, "kernc/backtesting.py", licence="AGPL-3.0"),
    _e("vectorbt", RULED_OUT, "Copyleft code", "Commons Clause limits paid use",
       AVOIDED, "polakowo/vectorbt", licence="Apache + Commons Clause"),
    _e("freqtrade", RULED_OUT, "Copyleft code", "Built for crypto, and GPL",
       AVOIDED, "freqtrade/freqtrade", licence="GPL-3.0"),
    _e("backtrader", RULED_OUT, "Copyleft code", "GPL",
       AVOIDED, "mementum/backtrader", licence="GPL-3.0"),
    _e("Yahoo search news", RULED_OUT, "Data that failed", "Returns unrelated US stories for Indian stocks",
       AVOIDED, "yfinance Search", runs_on="internet"),
    _e("yfinance news endpoint", RULED_OUT, "Data that failed", "Yahoo's /xhr/ncp address now returns 404",
       AVOIDED, "yfinance 1.3 Ticker.news", runs_on="internet"),
    _e("FinGPT forecaster", RULED_OUT, "Licence problems",
       "Built on Llama 2 (extra licence terms), and 7B is too heavy for a CPU server",
       AVOIDED, "FinGPT/fingpt-forecaster_dow30_llama2-7b_lora", 7_000, "Llama 2 base"),
)


REGISTER = tuple(
    replace(entry, phase=0 if entry.status == BUILT else PHASE_OF.get(entry.name))
    for entry in REGISTER
)


def in_phase(number: int) -> list[MindEntry]:
    """Everything that gets built in one phase."""
    return [e for e in REGISTER if e.phase == number]


def by_part(status: Optional[str] = None) -> dict[str, list[MindEntry]]:
    """The register grouped by part of TOM's mind, optionally only one status."""
    grouped: dict[str, list[MindEntry]] = {part: [] for part in PARTS}
    for entry in REGISTER:
        if status is None or entry.status == status:
            grouped[entry.part].append(entry)
    return grouped


def tree() -> dict:
    """TOM → part → group → entry, for drawing the mind map."""
    parts = []
    for part, entries in by_part().items():
        groups: dict[str, list[MindEntry]] = {}
        for entry in entries:
            groups.setdefault(entry.group, []).append(entry)
        parts.append({"name": part, "groups": [
            {"name": group, "entries": [e.__dict__ for e in items]} for group, items in groups.items()
        ]})
    return {"name": "TOM", "parts": parts}


def what_is(name: str) -> Optional[MindEntry]:
    """TOM asking about one of his parts by name (case-insensitive)."""
    wanted = name.strip().lower()
    return next((e for e in REGISTER if e.name.lower() == wanted), None)
