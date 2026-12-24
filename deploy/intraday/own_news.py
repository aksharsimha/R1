"""INTRADAY'S OWN NEWS (NEWSBLACKOUT fix, built 24 Dec 2026, parked). Paper money only.

Why: Intraday TOM read the news on only 5% of his looks (23 Dec: 58 of 1,159), because Google News is the source live
TOM uses, the server has one address, and Intraday must leave it to TOM (standing rule: TOM gets the fastest news first).

What this does instead:
  * reads a few public RSS feeds of Indian business papers that NO other TOM uses (see FEEDS), all stories in one batch,
    at most once every REFRESH_MIN minutes, never per stock;
  * keeps what it read in his OWN folder (tom_data/own_news/), never in TOM's or TV1's;
  * finds each stock's stories by its name in the headline (or the summary), with the same name rules the news scorer
    already uses, and hands them to the normal news path, so the scoring (3 sentiment models, connection score, rating
    phrases) is unchanged;
  * never asks Google, Yahoo, NSE, BSE or FYERS for anything (FORBIDDEN_HOSTS is checked at start);
  * backs off a site that refuses him (60 min, then 120, then off for the day) and caps requests per feed per day.

Off switch without a reinstall: create tom_data/own_news/OFF; Intraday then goes back to the old way (NewsYieldsToTom).
"""
from __future__ import annotations

import email.utils
import functools
import gzip
import html
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

log = logging.getLogger("tom")

# (publisher, feed url). Chosen on 24 Dec 2026 after a light laptop test: each answered 200, each allows feeds for every
# robot in its robots.txt, each had stories under ~2 hours old at noon. None of these hosts is used by live TOM or TV1.
FEEDS = (
    ("Economic Times", "https://economictimes.indiatimes.com/markets/stocks/news/rssfeeds/2146842.cms"),
    ("Economic Times", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    ("Mint", "https://www.livemint.com/rss/markets"),
    ("Mint", "https://www.livemint.com/rss/companies"),
    ("Business Standard", "https://www.business-standard.com/rss/markets-106.rss"),
    ("BusinessLine", "https://www.thehindubusinessline.com/markets/stock-markets/feeder/default.rss"),
    ("BusinessLine", "https://www.thehindubusinessline.com/companies/feeder/default.rss"),
)
# Hosts live TOM or TV1 use (news, prices, NIFTY, daily files, debates). Intraday's own news must never touch them.
FORBIDDEN_HOSTS = ("google.com", "feedburner.com", "googleapis.com", "yahoo.com", "nseindia.com", "bseindia.com",
                   "fyers.in", "groq.com", "gdeltproject.org")

REFRESH_MIN = 10            # one batch of all feeds at most every 10 minutes (about 40 batches, 280 requests a day)
MAX_PER_FEED_A_DAY = 60     # hard cap per feed, whatever happens
PAUSES_MIN = (60, 120)      # after a refusal (403/429/503): rest 60, then 120 minutes; the third refusal = off for the day
STALE_MIN = 30              # no feed answered for this long: say "news unavailable" instead of pretending there is none
LOOKBACK_DAYS = 3           # same window as the Google search TOM uses (when:3d)
KEEP_ITEMS = 3000
TIMEOUT_S = 8
GAP_S = 0.5                 # pause between two feeds of one batch
BATCH_BUDGET_S = 20         # a batch never holds up his look longer than this: the rest of the feeds wait for the next one
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
SOURCE_NAME = "Own feeds"

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def _host(url: str) -> str:
    return url.split("/")[2].lower()


def check_feeds(feeds=FEEDS) -> None:
    """Refuse to start with a feed on a host live TOM or TV1 uses."""
    for _name, url in feeds:
        host = _host(url)
        if not url.startswith("https://") or _forbidden(host):
            raise ValueError(f"own news: {host} is not allowed (shared with live TOM or not https)")


def _site(host: str) -> str:
    return ".".join(host.split(".")[-2:])


class _SameSiteRedirects(urllib.request.HTTPRedirectHandler):
    """REVIEW 24 Dec: urllib follows redirects on its own, so a feed that moved to a Google host (feedburner,
    feedproxy) would be read from the shared address. A redirect is followed only on https, to the same site, and never
    to a host live TOM or TV1 uses; anything else comes back as that 3xx status and the feed is skipped."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_host = urllib.parse.urlparse(newurl).hostname or ""
        old_host = urllib.parse.urlparse(req.full_url).hostname or ""
        if not newurl.startswith("https://") or _site(new_host) != _site(old_host) or _forbidden(new_host):
            raise urllib.error.HTTPError(req.full_url, code, f"redirect to {new_host} refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameSiteRedirects)


def _forbidden(host: str) -> bool:
    host = (host or "").lower()
    return any(host == f or host.endswith("." + f) for f in FORBIDDEN_HOSTS)


def _http_get(url: str, headers: dict) -> tuple[int, bytes, dict]:
    """(status, body, response headers). 304 comes back as a status, not an error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **headers})
    try:
        with _OPENER.open(req, timeout=TIMEOUT_S) as resp:
            body = resp.read()
            if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                body = gzip.decompress(body)
            return resp.status, body, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, b"", dict(exc.headers or {})


def _clean(text: str, most: int) -> str:
    return _SPACE.sub(" ", html.unescape(_TAG.sub(" ", html.unescape(text or "")))).strip()[:most]


def _to_utc(value: str) -> Optional[datetime]:
    try:
        stamp = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if stamp is None:
        return None
    if stamp.tzinfo is None:                       # Indian papers without a zone write IST
        stamp = stamp.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
    return stamp.astimezone(timezone.utc)


def parse_feed(body: bytes, publisher: str, seen_at: datetime) -> list[dict]:
    """RSS 2.0 items -> plain dicts. A broken feed raises ET.ParseError."""
    out = []
    for node in ET.fromstring(body).iter("item"):
        title = _clean(node.findtext("title") or "", 300)
        if not title:
            continue
        stamp = _to_utc(node.findtext("pubDate") or "")
        out.append({
            "title": title,
            "summary": _clean(node.findtext("description") or "", 400),
            "link": (node.findtext("link") or "").strip(),
            "publisher": publisher,
            "published": (stamp or seen_at).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "dated": stamp is not None,
            "seen": seen_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
    return out


def _key(item: dict) -> str:
    return item.get("link") or re.sub(r"\W+", " ", item.get("title", "").lower()).strip()


# ── name matching ───────────────────────────────────────────────────────────────────────────────────────────────────

def _symbol_aliases(ticker: str) -> list[str]:
    """'GMDCLTD.NS' -> ['GMDCLTD', 'GMDC']. Tickers only count in CAPITALS, so CLEAN or SWARA never match plain words.
    A cut-down alias needs 4+ letters (REVIEW 24 Dec: AMDIND -> 'AMD' matched the US chip maker, ISTLTD -> 'IST' matched
    '7:51 a.m. IST', MAXIND -> 'MAX')."""
    bare = ticker.upper().replace(".NS", "").replace(".BO", "")
    out = [bare] if len(bare) >= 3 else []
    for tail in ("LTD", "IND"):
        if bare.endswith(tail) and len(bare) - len(tail) >= 4:
            out.append(bare[: -len(tail)])
    return out


# Tickers that are also everyday market words in capitals (REVIEW 24 Dec: 'BSE' is in most stories as the exchange,
# 'GLOBAL-SOFTS/' is a Reuters slug). For these the ticker only counts right before 'shares', 'stock' or 'Ltd'.
_MARKET_WORDS = {"BSE", "NSE", "MCX", "IST", "IPO", "CEO", "CFO", "GDP", "RBI", "GST", "FII", "FPI", "DII", "USD", "INR",
                 "ETF", "SME", "PSU", "MSCI", "SEBI", "NIFTY", "GIFT", "GLOBAL", "EPS", "YTD", "AGM", "EGM", "QIP", "OFS",
                 "NCD", "NBFC", "AMC", "CPI", "WPI", "FD", "US", "UK", "EU", "AI", "IT", "EV"}
_COMPANY_WORD = r"(?:'s)?\s+(?:shares?|stocks?|ltd|limited|share price|q[1-4])\b"


def _mostly_capitals(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 20 and sum(c.isupper() for c in letters) > 0.7 * len(letters)


def ticker_in_capitals(text: str, ticker: str) -> bool:
    text = text or ""
    if _mostly_capitals(text):                     # an all-capitals headline or wire slug: every word looks like a ticker
        return False
    for a in _symbol_aliases(ticker):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(a)}(?![A-Za-z0-9])"
        if a in _MARKET_WORDS:
            pattern += rf"(?i:{_COMPANY_WORD})"
        if re.search(pattern, text):
            return True
    return False


_GENERIC = {"industries", "industry", "limited", "ltd", "india", "indian", "company", "co", "corporation", "corp",
            "technology", "technologies", "services", "service", "solutions", "systems", "and", "of", "the"}


def _initials_only(text: str, company: str) -> bool:
    """'L&T Technology Services' must not match every 'L&T' story: when the name's own words are only initials, the
    whole name has to be there."""
    words = re.findall(r"[a-z0-9]+", (company or "").lower())
    core = [w for w in words if w not in _generic_words()]       # REVIEW 24 Dec: the scorer's list, so 'L&T Finance' too
    if not core or any(len(w) > 2 for w in core):
        return False
    return f" {' '.join(words)} " not in " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "


# Tickers that are ordinary English words: one of these alone counts only right before 'shares', 'stock' or 'Ltd'.
_ORDINARY_WORDS = {"dollar", "global", "premier", "standard", "popular", "future", "vision", "prime",
                   "focus", "ideal", "liberty", "modern", "royal", "supreme", "unity", "stable", "steady", "bright"}

_LEGAL_TAIL = ("ltd", "limited", "inc", "corp", "corporation", "co", "company")


@functools.lru_cache(maxsize=1)
def _generic_words() -> frozenset:
    try:
        from news_sentiment import _GENERIC_NAME_WORDS
        return frozenset(set(_GENERIC_NAME_WORDS) | _GENERIC)
    except Exception:
        return frozenset(_GENERIC)


def _capitalised(text: str, word: str) -> bool:
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(word[:1].upper())}(?i:{re.escape(word[1:])})(?![A-Za-z0-9])",
                          text))


def _strict_name(text: str, company: str, ticker: str) -> bool:
    """A whole paper's feed names hundreds of firms, so one ordinary word must not tie a story to a stock (REVIEW 24 Dec:
    the scorer's one-word rule matched 'TVS Electronics' to Bharat Electronics, 'Indian Energy Exchange' to any
    'exchange', 'Dollar Industries' to the US dollar, 'Gujarat Industries Power' to any 'Gujarat', 'National Aluminium'
    to Vedanta Aluminium). Counts: the whole name; two or more distinctive words together; a one-word name written
    with a capital ('Infosys'); or one distinctive word that is the stock's own ticker, with a capital ('Hindalco')."""
    words = re.findall(r"[a-z0-9]+", (company or "").lower())
    while words and words[-1] in _LEGAL_TAIL:
        words.pop()
    if not words:
        return False
    flat = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
    whole = " ".join(words)
    if len(whole) >= 3 and f" {whole} " in flat and (len(words) >= 2 or _capitalised(text, words[0])):
        return True
    core = [w for w in words if w not in _generic_words()]
    if len(core) >= 2 and f" {' '.join(core)} " in flat:
        return True
    if len(core) == 1 and len(core[0]) >= 5 and core[0].upper() in _symbol_aliases(ticker):
        if core[0] in _ORDINARY_WORDS:                     # 'Dollar steadies near 21-month high' is not Dollar Industries
            return bool(re.search(rf"(?i)(?<![a-z0-9]){re.escape(core[0])}{_COMPANY_WORD}", text))
        return _capitalised(text, core[0])
    return False


def names_stock(text: str, company: str, ticker: str, names_company: Callable) -> bool:
    """True if ``text`` names this company: its name by the news scorer's own rules (case-blind, generic words dropped)
    AND by the stricter whole-feed rule above, or its ticker written in capitals as a whole word."""
    if not text:
        return False
    if names_company(text.lower(), company, "") and _strict_name(text, company, ticker) \
            and not _initials_only(text, company):                       # ticker rule: below, in capitals
        return True
    return ticker_in_capitals(text, ticker)


def _default_names_company():
    try:
        from news_sentiment import _names_company
        return _names_company
    except Exception:                                   # scorer not importable: a plain full-name match
        return lambda text, company, _t: bool(company) and f" {company.lower()} " in f" {re.sub(r'[^a-z0-9]+', ' ', text)} "


# ── the reader ──────────────────────────────────────────────────────────────────────────────────────────────────────

class OwnNews:
    """Intraday's own batch news reader. Thread-safe: TOM's cycle reads two stocks at a time."""

    def __init__(self, data_dir: str, feeds=FEEDS, fetch: Callable = _http_get,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc), sleep=time.sleep,
                 names_company: Optional[Callable] = None):
        check_feeds(feeds)
        self.feeds, self.fetch, self.clock, self.sleep = tuple(feeds), fetch, clock, sleep
        self.folder = os.path.join(data_dir, "own_news")
        os.makedirs(self.folder, exist_ok=True)
        self.names_company = names_company or _default_names_company()
        self.lock = threading.Lock()
        self.state = self._read("state.json", {})
        self.items: dict[str, dict] = {_key(i): i for i in self._read("items.json", [])}
        self.last_batch: Optional[datetime] = None

    # files (his own folder only; written whole, then renamed, so a crash never leaves half a file)
    def _read(self, name, default):
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return default

    def _write(self, name, value) -> None:
        path = os.path.join(self.folder, name)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=False)
        os.replace(tmp, path)

    def is_off(self) -> bool:
        return os.path.exists(os.path.join(self.folder, "OFF"))

    # one batch
    def _feed_state(self, url: str, today: str) -> dict:
        st = self.state.setdefault(url, {})
        if st.get("day") != today:
            st.update(day=today, sent=0, refusals=0, until="", ok_at=st.get("ok_at", ""))
        return st

    def refresh(self, force: bool = False) -> int:
        """Read every feed once if a batch is due; returns how many new stories came in."""
        with self.lock:
            now = self.clock()
            if not force and self.last_batch and now - self.last_batch < timedelta(minutes=REFRESH_MIN):
                return 0
            self.last_batch = now
            today, new, started = now.strftime("%Y-%m-%d"), 0, time.monotonic()
            for i, (publisher, url) in enumerate(self.feeds):
                if i and time.monotonic() - started > BATCH_BUDGET_S:
                    log.warning("own news: batch took over %d s; the other feeds wait for the next batch", BATCH_BUDGET_S)
                    break
                st = self._feed_state(url, today)
                if st["sent"] >= MAX_PER_FEED_A_DAY or st["refusals"] > len(PAUSES_MIN):
                    continue
                if st["until"] and now.isoformat() < st["until"]:
                    continue
                if i:
                    self.sleep(GAP_S)
                headers = {}
                if st.get("etag"):
                    headers["If-None-Match"] = st["etag"]
                if st.get("modified"):
                    headers["If-Modified-Since"] = st["modified"]
                st["sent"] += 1
                try:
                    status, body, resp = self.fetch(url, headers)
                except Exception as exc:                          # timeout, DNS, reset: skip this batch only
                    log.warning("own news: %s did not answer (%s)", _host(url), str(exc)[:80])
                    continue
                if status in (403, 429, 503):
                    st["refusals"] += 1
                    if st["refusals"] > len(PAUSES_MIN):
                        log.warning("own news: %s refused %d times today; off until tomorrow", _host(url), st["refusals"])
                    else:
                        rest = PAUSES_MIN[st["refusals"] - 1]
                        st["until"] = (now + timedelta(minutes=rest)).isoformat()
                        log.warning("own news: %s refused (%d); resting %d minutes", _host(url), status, rest)
                    continue
                if status == 304:
                    st["ok_at"] = now.isoformat()
                    continue
                if status != 200:
                    log.warning("own news: %s answered %d", _host(url), status)
                    continue
                try:
                    got = parse_feed(body, publisher, now)
                except ET.ParseError:
                    log.warning("own news: %s sent a feed that cannot be read", _host(url))
                    continue
                st["ok_at"] = now.isoformat()
                st["etag"], st["modified"] = resp.get("ETag") or resp.get("Etag") or "", resp.get("Last-Modified") or ""
                for item in got:
                    k = _key(item)
                    if k not in self.items:
                        self.items[k] = item
                        new += 1
            self._trim(now)
            try:
                self._write("state.json", self.state)
                if new:
                    self._write("items.json", list(self.items.values()))
            except OSError:
                log.exception("own news: could not save its files (stories kept in memory)")
            if new:
                log.info("own news: %d new stories (%d kept)", new, len(self.items))
            return new

    def _trim(self, now: datetime) -> None:
        edge = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        keep = sorted((i for i in self.items.values() if i["published"] >= edge), key=lambda i: i["published"])
        self.items = {_key(i): i for i in keep[-KEEP_ITEMS:]}

    def healthy(self) -> bool:
        edge = (self.clock() - timedelta(minutes=STALE_MIN)).isoformat()
        return any(st.get("ok_at", "") >= edge for st in self.state.values())

    # what TOM's news path asks for
    def stories_for(self, ticker: str, company: str, limit: int) -> list[dict]:
        """Newest first; stories that name the stock in the headline come before summary-only ones."""
        with self.lock:
            items = list(self.items.values())
        title_hits, summary_hits = [], []
        for it in items:
            if names_stock(it["title"], company, ticker, self.names_company):
                title_hits.append(it)
            elif names_stock(it.get("summary", ""), company, ticker, self.names_company):
                summary_hits.append(it)
        ordered = sorted(title_hits, key=lambda i: i["published"], reverse=True) + \
            sorted(summary_hits, key=lambda i: i["published"], reverse=True)
        seen, out = set(), []
        for it in ordered:                                  # the same story from two papers counts once
            k = re.sub(r"\W+", " ", it["title"].lower()).strip()
            if k in seen:
                continue
            seen.add(k)
            out.append(it)
            if len(out) >= limit:
                break
        return out

    def fetch_news(self, ticker: str, company: str, limit: int):
        """Same shape as news_sources.fetch_news: (items in yfinance's news shape, source name)."""
        self.refresh()
        if not self.healthy():
            from news_sources import NewsSourceError
            raise NewsSourceError("own feeds: none answered in the last %d minutes" % STALE_MIN)
        return [{"content": {
            "title": it["title"],
            "summary": it.get("summary", ""),
            "pubDate": it["published"],
            "provider": {"displayName": it["publisher"]},
            "clickThroughUrl": {"url": it.get("link", "")},
        }} for it in self.stories_for(ticker, company, limit)], SOURCE_NAME


def install(news_sentiment_module, news_sources_module, data_dir: str, **kw) -> Optional[OwnNews]:
    """Point Intraday's news path at his own feeds and shut every shared news door in his process.
    Returns None (and changes nothing) if tom_data/own_news/OFF exists."""
    own = OwnNews(data_dir, **kw)
    if own.is_off():
        log.info("own news is OFF (tom_data/own_news/OFF): the old news path is used")
        return None

    def shut(*_a, **_k):
        raise news_sources_module.NewsSourceError("not used by Intraday: his own feeds only")
    news_sources_module.google_news_items = shut          # belt and braces: nothing in his process reaches Google
    news_sources_module.yahoo_news_items = shut           # or Yahoo news
    news_sources_module.fetch_news = own.fetch_news
    news_sentiment_module.fetch_news = own.fetch_news
    try:
        news_sentiment_module.ETF_FALLBACK_MAP = {}       # the ETF fallback asks Yahoo directly; Intraday trades no ETFs
    except Exception:
        pass
    score = getattr(news_sentiment_module, "calculate_connection_score", None)
    if score is not None:
        def connection(title, summary, stock_name, ticker_symbol, sector_keywords=None):
            """A headline that names the stock only by its short ticker ('Shares of GMDC rally') counts as naming it
            (+50), as the full name would. Google's search found such stories by name; a whole-paper feed cannot."""
            got = score(title, summary, stock_name, ticker_symbol, sector_keywords)
            if got < 50 and ticker_in_capitals(title, ticker_symbol):     # under 50: the title award was missed
                got = min(100, got + 50)
            return got
        news_sentiment_module.calculate_connection_score = connection
    log.info("own news ON: %d feeds, one batch every %d minutes, nothing shared with TOM", len(own.feeds), REFRESH_MIN)
    return own
