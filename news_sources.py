"""
Per-stock news sources for news_sentiment.get_asset_sentiment, tried in order.

Why this exists (Dec 2026): yfinance's Ticker.news calls Yahoo's internal
``/xhr/ncp`` endpoint, which now returns HTTP 404 for every ticker. yfinance
1.3.0 reports that as "YAHOO! FINANCE IS CURRENTLY DOWN!". yfinance 1.8.0
reaches news again, but for NSE tickers Yahoo returns unrelated US stories.

Sources:
  * Google News RSS, India edition: free, no API key, per-company search,
    timestamped, Indian publishers. Unofficial feed, so it can change without notice.
  * Yahoo Finance via yfinance: kept as the backup (and as first choice for US tickers).

Every source returns items in yfinance's current news shape
(``{"content": {"title", "summary", "pubDate", "provider", "clickThroughUrl"}}``),
so the existing parsing in news_sentiment works unchanged.
"""

from __future__ import annotations

import email.utils
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from typing import Callable

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
_TIMEOUT_SECONDS = 8
_LOOKBACK_DAYS = 3
# Listing pages that show up in search results but carry no news.
_NOT_NEWS = re.compile(
    r"stock price, news, quote|share price today|share price live|stock price today|"
    r"price prediction|share price target|quote & history|quote and history|option chain|"
    r"stock price & chart|share price\s*(-|\||:|$)",
    re.IGNORECASE,
)
# Names the press actually uses, where they differ from the listed company name.
BRAND_NAMES = {
    "SUNPHARMA": "Sun Pharma",
    "BHARTIARTL": "Bharti Airtel",
    "LT": "Larsen & Toubro",
    "M&M": "Mahindra & Mahindra",
    "BAJAJ-AUTO": "Bajaj Auto",
    "HINDUNILVR": "Hindustan Unilever",
    "ULTRACEMCO": "UltraTech Cement",
}
_NAME_SUFFIXES = re.compile(r"\s+(limited|ltd\.?|corporation|corp\.?|company|co\.?|inc\.?)$", re.IGNORECASE)


class NewsSourceError(RuntimeError):
    """A source failed (network, HTTP or parse error), as opposed to having no stories."""


def short_company_name(name: str) -> str:
    """'Reliance Industries Ltd' -> 'Reliance Industries', 'Titan Company Ltd' -> 'Titan'."""
    cleaned = (name or "").strip()
    previous = None
    while previous != cleaned:
        previous = cleaned
        cleaned = _NAME_SUFFIXES.sub("", cleaned).strip()
    return cleaned


def is_indian_ticker(ticker: str) -> bool:
    """True for NSE (.NS) and BSE (.BO) tickers."""
    return ticker.upper().endswith((".NS", ".BO"))


def _rfc822_to_iso(value: str) -> str:
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        return response.read()


def google_news_items(company: str, limit: int, fetch: Callable[[str], bytes] = _http_get) -> list[dict]:
    """Stories from the last few days that name the company as a stock."""
    if not company:
        return []
    query = f'"{company}" (share OR shares OR stock OR NSE) when:{_LOOKBACK_DAYS}d'
    url = GOOGLE_NEWS_RSS.format(query=urllib.parse.quote(query))
    try:
        root = ET.fromstring(fetch(url))
    except ET.ParseError as exc:
        raise NewsSourceError(f"Google News returned unreadable XML: {exc}") from exc
    except Exception as exc:
        raise NewsSourceError(f"Google News request failed: {exc}") from exc

    items = []
    seen_titles: set[str] = set()
    for node in root.findall("./channel/item"):
        if len(items) >= limit:
            break
        title = (node.findtext("title") or "").strip()
        source = (node.findtext("source") or "").strip() or "Google News"
        suffix = f" - {source}"
        if title.endswith(suffix):           # Google appends " - Publisher" to every title
            title = title[: -len(suffix)].strip()
        key = re.sub(r"\W+", " ", title.lower()).strip()
        if not title or key in seen_titles or _NOT_NEWS.search(title):
            continue                          # duplicates and quote/prediction pages aren't news
        seen_titles.add(key)
        items.append({"content": {
            "title": title,
            "summary": "",                    # the RSS description is only a link, not a summary
            "pubDate": _rfc822_to_iso(node.findtext("pubDate") or ""),
            "provider": {"displayName": source},
            "clickThroughUrl": {"url": (node.findtext("link") or "").strip()},
        }})
    return items


def yahoo_news_items(ticker: str, limit: int) -> list[dict]:
    """Up to `limit` Yahoo news items; raises NewsSourceError on failure."""
    try:
        import yfinance as yf
        return list(yf.Ticker(ticker).news or [])[:limit]
    except Exception as exc:
        raise NewsSourceError(f"Yahoo Finance news failed: {exc}") from exc


def fetch_news(ticker: str, company: str, limit: int) -> tuple[list[dict], str]:
    """Return (items, source name) from the first source that has stories.

    Indian tickers try Google News first (Yahoo's Indian coverage is mostly
    unrelated US filler); other tickers try Yahoo first. An empty list with
    no error means the sources worked but had nothing. ``NewsSourceError`` is
    raised only when every source failed.
    """
    sources = [
        ("Google News", lambda: google_news_items(company, limit)),
        ("Yahoo Finance", lambda: yahoo_news_items(ticker, limit)),
    ]
    if not is_indian_ticker(ticker):
        sources.reverse()

    errors = []
    worked = None
    for name, fetch in sources:
        try:
            items = fetch()
        except NewsSourceError as exc:
            errors.append(str(exc))
            continue
        worked = worked or name
        if items:
            return items, name
    if worked is None:
        raise NewsSourceError("; ".join(errors))
    return [], worked
