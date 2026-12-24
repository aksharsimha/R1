"""
News Sentiment Engine — v2
============================
Changes vs v1:
  - get_asset_sentiment now accepts stock_name + sector_keywords as optional args
    (auto-inferred from ticker if not passed, so app.py calls without those args still work)
  - Default limit raised from 4 → 8
  - Connection Score (0–100) added per article
  - All articles permanently archived to news_archive.json (dedup by URL)
  - get_all_portfolio_sentiment() fetches news for EVERY stock in holdings.json
"""

import re
import json
import os
import tempfile
import threading
from datetime import datetime

import user_scope
import yfinance as yf

from news_sources import BRAND_NAMES, NewsSourceError, fetch_news, short_company_name

# ── Optional Streamlit cache — graceful no-op when running outside Streamlit ──
try:
    import streamlit as st
    _cache = st.cache_data(ttl=600)  # shorter than TOM's 15-min cycle, so every look reads fresh headlines
except Exception:
    def _cache(fn):  # type: ignore[misc]
        return fn

# ──────────────────────────────────────────────────────────────────────────────
# Constants
# ──────────────────────────────────────────────────────────────────────────────

# Always write next to this file, regardless of the process CWD
_HERE = os.path.dirname(os.path.abspath(__file__))
_shared_archive = os.path.join(_HERE, "news_archive.json")


class _ArchivePath(os.PathLike):
    """The archive of whoever this browser session belongs to (see user_scope), worked out each time it is
    opened; the shared setting outside a session."""

    def __fspath__(self):
        data_dir = user_scope.current()[0]
        return os.path.join(data_dir, "news_archive.json") if data_dir else _shared_archive

    def __add__(self, suffix):
        return os.fspath(self) + suffix


NEWS_ARCHIVE_FILE = _ArchivePath()

def set_data_dir(user_dir: str) -> None:
    """Redirect news archive storage to a user-specific directory."""
    global _shared_archive
    _shared_archive = os.path.join(user_dir, "news_archive.json")

POSITIVE_WORDS = {
    "surge", "surges", "gain", "gains", "profit", "profits", "growth", "jump", "jumps",
    "record", "bull", "bullish", "upgrade", "upgrades", "outperform", "beat", "beats",
    "higher", "positive", "strong", "dividend", "breakout", "soar", "soars", "rally", "rallies"
}

NEGATIVE_WORDS = {
    "drop", "drops", "fall", "falls", "loss", "losses", "decline", "declines", "plunge",
    "plunges", "crash", "bear", "bearish", "downgrade", "downgrades", "underperform",
    "miss", "misses", "lower", "negative", "weak", "selloff", "scandal", "lacklustre", "slump"
}

# Indian market context terms — used for +10 connection score bonus
INDIAN_MARKET_TERMS = {"nse", "bse", "nifty", "sensex", "dalal street", "sebi", "bombay stock", "national stock"}

# ETF fallback: if the ETF ticker returns 0 articles, search Yahoo Finance
# using these alternative tickers that have better news coverage.
# Key   = identifier as stored in holdings.json (lowercase comparison)
# Value = fallback ticker OR search term that yfinance accepts
ETF_FALLBACK_MAP = {
    "silverbees.ns": "SILVX",          # Silver price proxy
    "mon100.ns":     "QQQ",            # Nasdaq 100 ETF (US-listed, good news volume)
    "nxst.ns":       "NXST",           # Nexus Select Trust fallback
}

# Built-in sector keyword map keyed by ticker fragment (lowercase, no exchange suffix).
# Used for auto-inference when caller doesn't supply sector_keywords.
TICKER_SECTOR_MAP = {
    "tatasteel":  ["steel", "metal", "iron"],
    "recltd":     ["power", "electricity", "energy", "lending"],
    "rec":        ["power", "electricity", "energy", "lending"],
    "irctc":      ["railway", "rail", "tourism", "catering", "travel"],
    "jiofin":     ["finance", "financial", "jio", "banking", "nbfc"],
    "zomato":     ["food", "delivery", "restaurant", "quick commerce"],
    "eternal":    ["food", "delivery", "restaurant", "quick commerce"],
    "coalindia":  ["coal", "mining", "energy", "fossil"],
    "bel":        ["defence", "defense", "electronics", "bharat"],
    "silvbees":   ["silver", "metal", "commodity", "precious"],
    "goldbees":   ["gold", "commodity", "precious"],
    "niftybees":  ["index", "nifty", "etf", "fund"],
    "mofsl":      ["nasdaq", "fund", "etf", "index", "us market"],
    "motilal":    ["nasdaq", "fund", "etf", "index", "us market"],
    "nexus":      ["reit", "trust", "real estate", "mall", "retail"],
    "nxst":       ["reit", "trust", "real estate"],
}

CATEGORY_IMAGES = {
    "REAL ESTATE": "https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?w=600&auto=format&fit=crop&q=80",
    "EARNINGS": "https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=600&auto=format&fit=crop&q=80",
    "BANKING & FINANCE": "https://images.unsplash.com/photo-1559526324-4b87b5e36e44?w=600&auto=format&fit=crop&q=80",
    "TECHNOLOGY": "https://images.unsplash.com/photo-1518770660439-4636190af475?w=600&auto=format&fit=crop&q=80",
    "ENERGY & POWER": "https://images.unsplash.com/photo-1473341304170-971dccb5ac1e?w=600&auto=format&fit=crop&q=80",
    "COMMODITIES & METALS": "https://images.unsplash.com/photo-1579783902614-a3fb3927b675?w=600&auto=format&fit=crop&q=80",
    "MARKET UPDATE": "https://images.unsplash.com/photo-1611974789855-9c2a0a7236a3?w=600&auto=format&fit=crop&q=80",
}


def infer_article_category(title: str, summary: str = "", ticker: str = "") -> str:
    """Infer an overarching business category for an article."""
    text = f"{title} {summary} {ticker}".lower()
    if any(k in text for k in ["real estate", "reit", "nexus", "property", "mall", "infra", "housing", "construction", "nxst"]):
        return "REAL ESTATE"
    if any(k in text for k in ["earning", "q1", "q2", "q3", "q4", "revenue", "profit", "quarterly", "result", "ebitda", "margin"]):
        return "EARNINGS"
    if any(k in text for k in ["bank", "nbfc", "credit", "lending", "rbi", "interest rate", "repo", "finance", "jiofin", "hapt"]):
        return "BANKING & FINANCE"
    if any(k in text for k in ["tech", "software", "ai", "cloud", "digital", "delivery", "zomato", "it services", "cyber"]):
        return "TECHNOLOGY"
    if any(k in text for k in ["energy", "coal", "power", "oil", "gas", "electricity", "solar", "renewable", "rec"]):
        return "ENERGY & POWER"
    if any(k in text for k in ["metal", "steel", "iron", "mining", "silver", "gold", "commodity", "tata"]):
        return "COMMODITIES & METALS"
    return "MARKET UPDATE"


def _extract_thumbnail(content: dict, item: dict, category: str) -> str:
    """Extract thumbnail image URL from yfinance response or fallback to category photo."""
    thumb = content.get("thumbnail") or item.get("thumbnail")
    if isinstance(thumb, dict):
        resolutions = thumb.get("resolutions", [])
        if isinstance(resolutions, list) and resolutions:
            for r in reversed(resolutions):
                if isinstance(r, dict) and r.get("url"):
                    return r["url"]
        if thumb.get("url"):
            return thumb["url"]
    elif isinstance(thumb, str) and thumb.startswith("http"):
        return thumb
    return CATEGORY_IMAGES.get(category, CATEGORY_IMAGES["MARKET UPDATE"])


def _calculate_reading_time(text: str) -> str:
    """Calculate estimated read time based on word count."""
    words = len(clean_text(text).split())
    minutes = max(1, (words + 35) // 45)
    return f"{minutes} min read"


def get_market_breadth_data() -> dict:
    """Fetch live Indian indices, market status, and advances/declines distribution."""
    import nse_live as _nse
    import pytz
    ist = pytz.timezone("Asia/Kolkata")
    now = datetime.now(ist)

    # Detect market hours (9:15 AM - 3:30 PM IST, Mon-Fri)
    is_open = _nse.is_market_open() if hasattr(_nse, "is_market_open") else (now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) <= (15, 30))
    status_text = "Open" if is_open else "Closed"
    closes_text = "Closes 3:30 PM" if is_open else "Opens 9:15 AM"

    # NIFTY and SENSEX real-time / yfinance cache
    nifty = sensex = None      # None = no live value; never show an invented one
    # Live FYERS index values first (instant, no delay); yfinance below otherwise
    try:
        live = _nse.get_realtime_index_quotes()
    except Exception:
        live = {}
    for label, target in (("NIFTY 50", "nifty"), ("SENSEX", "sensex")):
        q = live.get(label)
        if q and q.get("last"):
            prev = q["last"] / (1 + q["chg"] / 100) if q.get("chg") is not None else q["last"]
            val = {"last": q["last"], "chg": q.get("chg") or 0.0, "chg_abs": q["last"] - prev}
            if target == "nifty":
                nifty = val
            else:
                sensex = val
    try:
        if yf and len(live) < 2:
            n_tick = yf.Ticker("^NSEI").fast_info
            if n_tick and getattr(n_tick, "last_price", None):
                n_last = float(n_tick.last_price)
                n_prev = float(n_tick.previous_close or n_last)
                nifty = {
                    "last": n_last,
                    "chg_abs": n_last - n_prev,
                    "chg": ((n_last - n_prev) / n_prev * 100) if n_prev else 0.0,
                }
            s_tick = yf.Ticker("^BSESN").fast_info
            if s_tick and getattr(s_tick, "last_price", None):
                s_last = float(s_tick.last_price)
                s_prev = float(s_tick.previous_close or s_last)
                sensex = {
                    "last": s_last,
                    "chg_abs": s_last - s_prev,
                    "chg": ((s_last - s_prev) / s_prev * 100) if s_prev else 0.0,
                }
    except Exception:
        pass

    return {
        "status": status_text,
        "status_sub": closes_text,
        "is_open": is_open,
        "nifty": nifty,
        "sensex": sensex,
    }


# ──────────────────────────────────────────────────────────────────────────────
# Text helpers (unchanged from v1)
# ──────────────────────────────────────────────────────────────────────────────

def clean_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r'[^\w\s]', '', text.lower())


def calculate_text_sentiment(text: str) -> float:
    """Returns a sentiment score between -1.0 and +1.0 via keyword matching."""
    words = clean_text(text).split()
    pos_count = sum(1 for w in words if w in POSITIVE_WORDS)
    neg_count = sum(1 for w in words if w in NEGATIVE_WORDS)
    total = pos_count + neg_count
    if total == 0:
        return 0.0
    return (pos_count - neg_count) / total


# ──────────────────────────────────────────────────────────────────────────────
# Connection Score
# ──────────────────────────────────────────────────────────────────────────────

def _company_name_for(ticker_symbol: str) -> str:
    """'INFY.NS' -> 'Infosys' (via stock_search); falls back to the bare ticker."""
    bare = ticker_symbol.replace(".NS", "").replace(".BO", "")
    if bare.upper() in BRAND_NAMES:
        return BRAND_NAMES[bare.upper()]
    try:
        import stock_search
        return short_company_name(stock_search.get_company_name(bare)) or bare
    except Exception:
        return bare


def _infer_sector_keywords(ticker_symbol: str) -> list:
    """
    Auto-infer sector keywords from the ticker symbol using the built-in map.
    Falls back to an empty list if no match is found.
    """
    base = ticker_symbol.lower().replace(".ns", "").replace(".bo", "").replace(".bse", "")
    for key, keywords in TICKER_SECTOR_MAP.items():
        if key in base:
            return keywords
    return []


# Words that appear in many company names and must never, on their own, tie a headline to a company.
_GENERIC_NAME_WORDS = {
    "industries", "industry", "limited", "ltd", "india", "indian", "company", "co", "corporation", "corp", "inc",
    "enterprises", "enterprise", "holdings", "holding", "group", "international", "global", "services", "service",
    "solutions", "technologies", "technology", "tech", "systems", "products", "product", "finance", "financial",
    "bank", "the", "and", "of", "&", "investments", "investment", "capital", "ventures", "infra", "infrastructure",
    "projects", "developers", "development", "power", "energy", "pharma", "pharmaceuticals", "chemicals", "motors",
    "steel", "cement", "textiles", "foods", "consumer", "life", "insurance", "securities", "housing", "realty",
    "national", "united", "general", "new", "first", "southern", "northern", "eastern", "western", "bharat",
}


def _names_company(text: str, stock_name: str, ticker_clean: str) -> bool:
    """True if ``text`` (lower-case) names this company: its ticker as a whole word; its full name as a phrase
    (legal suffixes dropped, e.g. "bank of india", "jk tyre industries"); or its distinctive name -- generic words
    removed -- when that is clearly unique (2+ words, or one word of 6+ letters such as "balkrishna")."""
    if not text:
        return False
    flat = " " + re.sub(r"[^a-z0-9]+", " ", text) + " "
    def has(phrase):
        return len(phrase) >= 3 and f" {phrase} " in flat
    if ticker_clean and len(ticker_clean) >= 3 and has(ticker_clean):
        return True
    words = re.findall(r"[a-z0-9]+", (stock_name or "").lower())
    while words and words[-1] in ("ltd", "limited", "inc", "corp", "corporation", "co", "company"):
        words.pop()
    if len(words) >= 2 and has(" ".join(words)):
        return True
    core = [w for w in words if w not in _GENERIC_NAME_WORDS]
    if len(core) >= 2 and has(" ".join(core)):
        return True
    return len(core) == 1 and len(core[0]) >= 6 and has(core[0])


def calculate_connection_score(
    title: str,
    summary: str,
    stock_name: str,
    ticker_symbol: str,
    sector_keywords: list = None,
) -> int:
    """
    Measures how directly relevant an article is to the specific holding.

    Scoring:
      +50  title contains stock name or ticker
      +25  title contains a sector keyword
      +15  summary contains stock name or ticker
      +10  article mentions Indian market terms (NSE/BSE/Nifty/Sensex)
      Max: 100
    """
    score = 0
    title_lower = (title or "").lower()
    summary_lower = (summary or "").lower()

    # Clean ticker to bare symbol (e.g. "TATASTEEL.NS" → "tatasteel")
    ticker_clean = ticker_symbol.lower().replace(".ns", "").replace(".bo", "").replace(".bse", "")

    # +50 — title names THIS company (14 Dec 2026 fix: generic name words like "Industries", "India",
    # "Finance" used to match other companies' headlines, e.g. "Balkrishna Industries" counted as JK Tyre news)
    if _names_company(title_lower, stock_name, ticker_clean):
        score += 50

    # +25 — title contains a sector keyword
    kws = sector_keywords if sector_keywords else _infer_sector_keywords(ticker_symbol)
    for kw in kws:
        if kw.lower() in title_lower:
            score += 25
            break  # only award once

    # +15 — summary names this company (same distinctive-name rule as the title)
    if _names_company(summary_lower, stock_name, ticker_clean):
        score += 15

    # +10 — mentions Indian market context
    combined = title_lower + " " + summary_lower
    if any(term in combined for term in INDIAN_MARKET_TERMS):
        score += 10

    return min(score, 100)


def _connection_badge(score: int) -> str:
    if score >= 75:
        return "🔴 High"
    elif score >= 40:
        return "🟡 Medium"
    else:
        return "⚪ Low"


# ──────────────────────────────────────────────────────────────────────────────
# News Archive (persistent disk storage)
# ──────────────────────────────────────────────────────────────────────────────

class _ArchiveUnreadable(Exception):
    """The archive file exists but can't be parsed; never overwrite it."""


# News is fetched from several threads at once (the News tab's pool, TOM's 8-thread
# snapshot fetch). Without this lock, two threads could read, append and write the
# archive at the same moment and one would silently drop the other's articles.
_ARCHIVE_LOCK = threading.Lock()


def _load_archive(strict: bool = False) -> dict:
    """Load news_archive.json from disk.

    Missing file -> {}. Unreadable file -> {} for readers, but with ``strict=True``
    (used before writing) it raises, so a damaged archive is never replaced by a
    near-empty one. That is how 243 articles were lost on 3 Dec 2026.
    """
    if not os.path.exists(NEWS_ARCHIVE_FILE):
        return {}
    with open(NEWS_ARCHIVE_FILE, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except Exception as exc:
            if strict:
                raise _ArchiveUnreadable(str(exc)) from exc
            return {}
    return data if isinstance(data, dict) else {}


def _save_archive(archive: dict) -> None:
    """
    Atomically persist the news archive to disk.
    Writes to a uniquely named temp file first (so concurrent writers can't
    interleave into one shared .tmp), then os.replace() so the real file is
    never left truncated if the process is interrupted mid-write.
    """
    folder = os.path.dirname(NEWS_ARCHIVE_FILE) or "."
    fd, tmp = tempfile.mkstemp(prefix=".news_archive_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(archive, f, indent=2, ensure_ascii=False)
        os.replace(tmp, NEWS_ARCHIVE_FILE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def get_archived_articles() -> dict:
    """Public helper — returns the full archive dict {ticker: [articles]}."""
    return _load_archive()


def _append_to_archive(ticker_symbol: str, article_record: dict) -> None:
    """
    Append article_record to the archive under ticker_symbol.
    Deduplication key:
      - URL when non-blank (primary key)
      - title + date[:10] when URL is blank (fallback — prevents Coal India
        'Basic Materials Roundup' type articles from duplicating every fetch)
    """
    with _ARCHIVE_LOCK:                      # one read-modify-write at a time
        try:
            archive = _load_archive(strict=True)
        except _ArchiveUnreadable:
            return                           # never overwrite an archive we couldn't read
        if ticker_symbol not in archive:
            archive[ticker_symbol] = []

        url = article_record.get("url", "").strip()

        if url:
            # Primary dedup: URL
            existing_urls = {a.get("url", "").strip() for a in archive[ticker_symbol]}
            if url in existing_urls:
                return  # Already stored — skip
        else:
            # Fallback dedup: title + date (first 10 chars)
            def _title_date_key(a):
                return (a.get("title", "").strip(), str(a.get("date", ""))[:10])

            this_key = (article_record.get("title", "").strip(),
                        str(article_record.get("date", ""))[:10])
            existing_keys = {_title_date_key(a) for a in archive[ticker_symbol]}
            if this_key in existing_keys:
                return  # Same headline + same date — skip

        archive[ticker_symbol].append(article_record)
        _save_archive(archive)


# ──────────────────────────────────────────────────────────────────────────────
# Core sentiment fetch — called per ticker
# ──────────────────────────────────────────────────────────────────────────────

@_cache
def get_asset_sentiment(
    ticker_symbol: str,
    stock_name: str = "",
    sector_keywords: tuple = None,
    limit: int = 8,
) -> dict:
    """
    Fetch and grade up to `limit` news articles for `ticker_symbol`.

    Parameters
    ----------
    ticker_symbol    : Yahoo Finance ticker (e.g. "TATASTEEL.NS")
    stock_name       : Human-readable name — used in connection score matching.
                       Auto-inferred from ticker if empty.
    sector_keywords  : Optional list of sector words for connection scoring.
                       Auto-inferred from TICKER_SECTOR_MAP if None.
    limit            : Max articles to process. Default 8.

    Returns
    -------
    dict with keys:
      score         : float — average sentiment score (-1.0 to +1.0)
      status        : str  — "Bullish" | "Bearish" | "Neutral"
      articles      : list of article dicts
      error         : str (only present on failure)
    """
    # Infer stock_name from ticker if not provided: the real company name
    # ("Infosys"), not the ticker ("INFY"), so news searches and scoring match.
    if not stock_name:
        stock_name = _company_name_for(ticker_symbol)

    # Auto-infer sector keywords if not provided
    if sector_keywords is None:
        sector_keywords = _infer_sector_keywords(ticker_symbol)

    try:
        # Google News first for Indian tickers, Yahoo as backup (see news_sources.py)
        try:
            news_items, news_source = fetch_news(ticker_symbol, short_company_name(stock_name), limit)
        except NewsSourceError as exc:
            return {"score": 0.0, "status": "Error", "articles": [], "error": str(exc)}

        # ── ETF fallback: if 0 articles returned, try the fallback ticker ─────
        if not news_items:
            fallback_ticker = ETF_FALLBACK_MAP.get(ticker_symbol.lower())
            if fallback_ticker:
                try:
                    fallback_items = yf.Ticker(fallback_ticker).news or []
                    if fallback_items:
                        news_items, news_source = fallback_items, "Yahoo Finance"
                except Exception:
                    pass  # fallback failed too — continue with empty list

        if not news_items:
            return {"score": 0.0, "status": "Neutral", "articles": [], "source": news_source}

        articles = []
        total_score = 0.0
        today_str = datetime.now().strftime("%Y-%m-%d")

        for item in news_items[:limit]:
            if not item or not isinstance(item, dict):
                continue
            # Handle both old and new yfinance news dict formats.
            # Use 'or item' so that if "content" key exists but is None,
            # we fall back to the item dict itself instead of crashing.
            content = item.get("content") or item
            if not isinstance(content, dict):
                continue

            title   = content.get("title", "") or ""
            summary = content.get("summary", "") or ""
            link    = (
                (content.get("clickThroughUrl") or {}).get("url", "")
                or content.get("link", "")
                or ""
            )
            pub_date = (
                content.get("pubDate", "")
                or content.get("providerPublishTime", "")
                or ""
            )
            provider = (
                (content.get("provider") or {}).get("displayName", "Unknown")
                or content.get("publisher", "Unknown")
                or "Unknown"
            )

            # ── Sentiment grading (unchanged from v1) ─────────────────────────
            title_score   = calculate_text_sentiment(title)
            summary_score = calculate_text_sentiment(summary)
            article_score = (title_score * 2.0 + summary_score) / 3.0

            if article_score > 0.2:
                sentiment_label = "🟢 Positive"
            elif article_score < -0.2:
                sentiment_label = "🔴 Negative"
            else:
                sentiment_label = "⚪ Neutral"

            # ── Connection Score (new) ─────────────────────────────────────────
            conn_score = calculate_connection_score(
                title, summary, stock_name, ticker_symbol, sector_keywords
            )
            conn_badge = _connection_badge(conn_score)

            # ── Category & Thumbnail ──────────────────────────────────────────
            category = infer_article_category(title, summary, ticker_symbol)
            image_url = _extract_thumbnail(content, item, category)
            read_time = _calculate_reading_time(title + " " + summary)

            article_dict = {
                "title":            title,
                "summary":          summary,
                "link":             link,
                "provider":         provider,
                "date":             pub_date,
                "score":            article_score,
                "sentiment_label":  sentiment_label,
                "connection_score": conn_score,
                "connection_badge": conn_badge,
                "category":         category,
                "image_url":        image_url,
                "read_time":        read_time,
                "stock_name":       stock_name,
                "ticker":           ticker_symbol,
            }
            articles.append(article_dict)
            total_score += article_score

            # ── Persist to archive ─────────────────────────────────────────────
            archive_record = {
                "date":             pub_date if pub_date else today_str,
                "title":            title,
                "summary":          summary,
                "url":              link,
                "sentiment_score":  round(article_score, 4),
                "sentiment_label":  sentiment_label,
                "connection_score": conn_score,
                "category":         category,
                "image_url":        image_url,
                "read_time":        read_time,
                "stock_name":       stock_name,
                "ticker":           ticker_symbol,
            }
            try:
                _append_to_archive(ticker_symbol, archive_record)
            except Exception:
                pass  # Archive failure must never crash live sentiment display

        avg_score = total_score / len(articles) if articles else 0.0

        if avg_score > 0.15:
            overall = "Bullish"
        elif avg_score < -0.15:
            overall = "Bearish"
        else:
            overall = "Neutral"

        return {
            "score":    avg_score,
            "status":   overall,
            "articles": articles,
            "source":   news_source,
        }

    except Exception as e:
        return {"score": 0.0, "status": "Error", "articles": [], "error": str(e)}


# ──────────────────────────────────────────────────────────────────────────────
# Batch function — ALL stocks in portfolio
# ──────────────────────────────────────────────────────────────────────────────

def get_all_portfolio_sentiment(holdings_file: str = "holdings.json") -> dict:
    """
    Reads every holding from holdings_file and fetches sentiment for each one.

    This is the "cover all stocks" function — it is not limited to top 5 or any
    fixed count. If the user adds or removes a stock, the next call automatically
    covers the updated list.

    Returns
    -------
    dict keyed by ticker symbol:
    {
      "TATASTEEL.NS": { score, status, articles },
      "IRCTC.NS":     { ... },
      ...
    }

    All articles are saved to news_archive.json as a side effect.
    """
    try:
        from risk_analyzer import load_holdings
        holdings = load_holdings(holdings_file)
    except Exception:
        return {}

    results = {}
    for holding in holdings:
        identifier = getattr(holding, "identifier", None)
        name = getattr(holding, "name", "")
        if not identifier:
            continue
        results[identifier] = get_asset_sentiment(
            ticker_symbol=identifier,
            stock_name=name,
            limit=8,
        )
    return results


# ──────────────────────────────────────────────────────────────────────────────
# Archive reader — for history display
# ──────────────────────────────────────────────────────────────────────────────

def get_archived_articles(ticker_symbol: str = None) -> dict:
    """
    Return archived articles from disk.

    If ticker_symbol is provided → returns list of articles for that ticker.
    If ticker_symbol is None     → returns the full archive dict.
    """
    archive = _load_archive()
    if ticker_symbol is not None:
        return archive.get(ticker_symbol, [])
    return archive


# ──────────────────────────────────────────────────────────────────────────────
# Comprehensive Live Market News Feed
# ──────────────────────────────────────────────────────────────────────────────

def get_live_market_feed(current_assets=None, limit_per_source=4) -> list:
    """
    Fetches real live news articles for portfolio assets AND Indian market benchmarks.
    Guarantees a rich, populated live news feed at all times with real headlines and images.
    """
    seen_urls = set()
    articles = []
    
    # 1. Fetch from user's current holdings
    if current_assets:
        for asset_obj in current_assets:
            ident = getattr(asset_obj, "identifier", None)
            name = getattr(asset_obj, "name", ident or "")
            if ident:
                res = get_asset_sentiment(ident, stock_name=name, limit=limit_per_source)
                for a in res.get("articles", []):
                    u = a.get("link", "") or a.get("title", "")
                    if u and u not in seen_urls:
                        seen_urls.add(u)
                        articles.append(a)

    # 2. Supplement with real live market headlines from key Indian market tickers
    market_tickers = [
        ("^NSEI", "NIFTY 50", "MARKET UPDATE"),
        ("RELIANCE.NS", "Reliance Industries", "ENERGY & POWER"),
        ("HDFCBANK.NS", "HDFC Bank", "BANKING & FINANCE"),
        ("TCS.NS", "Tata Consultancy Services", "TECHNOLOGY"),
        ("TATAMOTORS.NS", "Tata Motors", "AUTOMOTIVE"),
        ("INFY.NS", "Infosys", "TECHNOLOGY"),
    ]
    
    for ticker_sym, comp_name, default_cat in market_tickers:
        if len(articles) >= 15:
            break
        try:
            res = get_asset_sentiment(ticker_sym, stock_name=comp_name, limit=3)
            for a in res.get("articles", []):
                u = a.get("link", "") or a.get("title", "")
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    if not a.get("category") or a.get("category") == "MARKET UPDATE":
                        a["category"] = infer_article_category(a.get("title", ""), a.get("summary", ""), default_cat)
                    articles.append(a)
        except Exception:
            continue
            
    return articles

