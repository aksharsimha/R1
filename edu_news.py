"""
Education news: the logic behind the Education side's Market News page (task T2).

The professional News page needs a paid pass. This one is free for every learner, with a daily
allowance of stories they can open. A News pass, if they own one, removes the allowance.

This module has no Streamlit code, so it can be tested on its own:
  * fetch_topic()      headlines for one topic, from Google News RSS (India edition, no key)
  * words_to_know()    plain-English meanings of the market words in a headline
  * reads_today() ...  the daily allowance, kept in the learner's education progress

Headlines are shown for learning only. Tip-style headlines ("stocks to buy", "target price") are
left out, because QUEST never tells a user what to trade.
"""

from __future__ import annotations

import email.utils
import hashlib
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

# ── Settings ─────────────────────────────────────────────────────────────────
FREE_STORIES_PER_DAY = 10     # different stories a learner can open each day without a pass
STORIES_PER_TOPIC = 12        # headlines listed under each topic
LOOKBACK_DAYS = 3
PROGRESS_KEY = "edu_news_reads"

IST = timezone(timedelta(hours=5, minutes=30))
_FEED_URL = "https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
_TIMEOUT_SECONDS = 8
_MAX_BYTES = 3_000_000


class NewsUnavailable(RuntimeError):
    """The feed could not be read (as opposed to having no stories)."""


# ── Topics ───────────────────────────────────────────────────────────────────
# "why" and "ask" are the lesson shown with every story opened under that topic.
TOPICS = {
    "Markets": {
        "icon": "📈",
        "query": "(Nifty OR Sensex) stock market",
        "why": "The Nifty and Sensex track a basket of large Indian companies, so they show the mood of the "
               "whole market, not of one stock. One day's move is mostly noise. Longer trends tell you more.",
        "ask": "Does the headline give a cause for the move, or only describe it? How could you check the cause?",
    },
    "Economy": {
        "icon": "🏛️",
        "query": "(RBI OR inflation OR GDP) India economy",
        "why": "Interest rates and inflation reach almost every company. When borrowing costs more, companies and "
               "families tend to spend less. When prices rise fast, savings buy less.",
        "ask": "Who gains and who loses from this: borrowers, savers, or companies with a lot of debt?",
    },
    "Results": {
        "icon": "📊",
        "query": "\"net profit\" quarter results India company",
        "why": "Listed companies publish their results every three months. Prices often react to how the numbers "
               "compare with what people expected, so a stock can fall on a good profit.",
        "ask": "Is profit growing because sales grew, or because of something that happens only once?",
    },
    "IPOs": {
        "icon": "🔔",
        "query": "IPO India SEBI listing",
        "why": "In an IPO a company sells shares to the public for the first time. High demand shows interest. "
               "It does not show that the price is fair or that the company will do well.",
        "ask": "Will the money go into the business, or to existing owners who are selling their shares?",
    },
    "Commodities": {
        "icon": "🪙",
        "query": "(gold OR silver OR crude oil) prices market",
        "why": "India imports most of its crude oil and much of its gold. Dearer oil can raise costs and weaken "
               "the rupee. People often turn to gold when they feel unsure about other investments.",
        "ask": "Which Indian industries pay more when this price goes up, and which earn more?",
    },
    "World": {
        "icon": "🌍",
        "query": "(\"Wall Street\" OR \"Federal Reserve\") stocks",
        "why": "Money moves between countries. US interest rates and US shares affect how much foreign investors "
               "put into India, and what Indian exporters earn.",
        "ask": "How could this reach an Indian company: through the dollar, its customers, or foreign investors?",
    },
    "Funds": {
        "icon": "🧺",
        "query": "(\"mutual fund\" OR SIP) India investors",
        "why": "A mutual fund pools money from many people and spreads it across many investments. That lowers the "
               "damage one bad company can do, but the value can still fall.",
        "ask": "What does the fund charge each year, and what does it actually own?",
    },
}

# ── Words to know ────────────────────────────────────────────────────────────
# (word shown, pattern to look for, meaning). Patterns ignore case and match whole words.
GLOSSARY = [
    ("Nifty 50", r"(?<!bank )(?<!gift )nifty(?: ?50(?!\d))?(?! ?(?:bank|it|auto|pharma|metal|midcap|smallcap|next|india|media|realty|fmcg|psu|"
     r"financial|energy|futures|\d+)\b)", "An index of 50 large companies listed on the NSE."),
    ("Sensex", r"sensex(?! next)", "An index of 30 large companies listed on the BSE."),
    ("Index", r"index|indices", "A number that tracks a group of shares together."),
    ("IPO", r"ipos?", "Initial public offering: a company's first sale of shares to the public."),
    ("Subscription", r"(?:over|under)?subscribed|subscription",
     "Applying for shares in an IPO. '65 times subscribed' means 65 were asked for per share on offer."),
    ("Allotment", r"allotment|allotted", "The step where IPO applicants find out how many shares they received."),
    ("Listing", r"listing|debuts?", "The day a company's shares start trading on an exchange."),
    ("SEBI", r"sebi", "The regulator of India's stock markets."),
    ("RBI", r"rbi|reserve bank of india", "India's central bank. It sets the key interest rate."),
    ("Repo rate", r"(?<!reverse )repo(?: rate)?", "The rate at which the RBI lends to banks. It influences loan rates."),
    ("Rate hike or cut", r"(?<!gst )(?<!tax )rate (?:hikes?|cuts?)|(?:hikes?|cuts?) (?:interest |repo )?rates?",
     "A central bank raising or lowering its key interest rate."),
    ("Inflation", r"inflation|cpi|wpi", "How fast prices in general are rising."),
    ("GDP", r"gdp", "Gross domestic product: the value of everything a country produces in a period."),
    ("Fiscal year", r"fy ?['’]?\d{2,4}|fiscal(?! deficit)", "India's financial year runs from April to March. FY27 ends in March 2027."),
    ("Quarter", r"q[1-4](?:fy\d{2,4})?|quarter(?:ly)?",
     "A three-month reporting period. In India, Q1 is usually April to June."),
    ("YoY", r"yoy|year[- ]on[- ]year", "Year on year: compared with the same period last year."),
    ("Revenue", r"revenues?|sales|turnover", "All the money a company takes in, before any costs."),
    ("Net profit", r"net profits?|(?-i:PAT)", "What is left after all costs, interest and tax."),
    ("EBITDA", r"ebitda", "Profit before interest, tax, depreciation and amortisation."),
    ("Margin", r"margins?", "Profit as a share of revenue."),
    ("Dividend", r"dividends?", "Part of a company's profit paid out to its shareholders."),
    ("FII / FPI", r"fiis?|fpis?|foreign investors?", "Foreign investors who buy Indian shares and bonds."),
    ("DII", r"diis?", "Domestic institutions, such as Indian mutual funds and insurers."),
    ("Mutual fund", r"mutual funds?", "A pool of many people's money, run by a fund manager."),
    ("SIP", r"(?-i:SIPs?)", "Systematic investment plan: investing a fixed amount at regular intervals."),
    ("ETF", r"etfs?", "Exchange-traded fund: a fund bought and sold on an exchange like a share."),
    ("Bull market", r"bulls?|bullish|rally|rallies", "Bulls expect prices to rise. A rally is a run of rising prices."),
    ("Bear market", r"bears?|bearish", "Bears expect prices to fall."),
    ("Sell-off", r"sell[- ]?offs?|(?:market|stocks?|shares?|sensex) crash(?:es)?", "Many people selling at once, pushing prices down."),
    ("Correction", r"corrections?", "A fall of about 10% or more from a recent high."),
    ("Volatility", r"volatil(?:e|ity)|vix", "How sharply prices swing up and down."),
    ("Bond yield", r"(?:bond|treasury) yields?|bonds?|treasuries",
     "A bond is a loan to a government or company. Its yield is the yearly return at today's price."),
    ("Federal Reserve", r"(?-i:Fed|FED)|federal reserve", "The central bank of the United States."),
    ("Crude oil", r"crude|brent", "Unrefined oil. Brent is the price most of the world quotes."),
    ("Rupee", r"rupee", "A weaker rupee makes imports cost more and helps exporters."),
    ("LTCG / STCG", r"ltcg|stcg|capital gains", "Long- and short-term capital gains: profit from selling an investment, taxed by how long you held it."),
]
_GLOSSARY = [(word, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE), meaning)
             for word, pattern, meaning in GLOSSARY]

# Tips and predictions: never shown. One rule per line, joined below.
_THING = r"(?:stocks?|shares?|funds?|etfs?|ipos?|sips?|scrips?|schemes?)"
_TIPS = re.compile(r"\b(?:" + "|".join((
    rf"{_THING} to (?:buy|sell|watch|bet|avoid|invest|accumulate|own)",
    r"(?:themes?|sectors?|names?) to watch|investing themes",
    r"(?:buy|sell|hold)(?:ing)?,? (?:or|and) (?:buy|sell|hold|avoid|subscribe)",
    r"should (?:you|i|we|investors?)|should have [\w ]*investors",
    r"time to (?:buy|sell|exit|book|take profits?)",
    r"(?:price|share|stock) targets?|target prices?|target (?:raised|cut|hiked|lowered|(?:of |at )?(?:rs\.?|₹))|\d+% upside|(?:could|may|might|will) (?:double|triple|soar)",
    r"(?:could|may|might|will) (?:hit|reach|touch) (?:rs\.?|₹|\$) ?\d",
    r"initiates? (?:[\w-]+ ){0,3}(?:buy|sell|hold|coverage)|(?:nifty|sensex|gold|silver|stock|share|price) forecast",
    r"picks|(?:buy|sell) (?:call|rating|these|this|now)|analyst calls|stock calls|stock analysis|analysts spotlight",
    r"(?:intraday|trading|stock|share|market) (?:tips?|ideas?|calls?|guide)",
    r"(?:rated|(?:up|down)grade[sd]? (?:[\w&-]+ ){0,3}to)\W+(?:strong )?(?:buy|hold|sell|overweight|outperform|underperform)",
    rf"recommend(?:s|ed)? (?:[\w-]+ ){{0,3}}{_THING}|recommend(?:s|ed)? (?:buying|selling|holding)|"
    r"(?:stock|share|brokerage) recommendations?|stocks? .*\b\d+ names",
    r"multibaggers?|gmp|grey market|predictions?|piling into|one of .{0,40}\bbets?|safe bets?",
    rf"(?:this|these) (?:[\w-]+ ){{0,3}}{_THING}(?! market| exchange)",
    rf"(?:which|what) (?:[\w-]+ ){{0,2}}{_THING} (?:could|should|will|may)",
    rf"(?:best|top|no\.? ?1|number one|top-performing|best-performing) (?:\d+ )?(?:[\w-]+ ){{0,2}}{_THING}",
    rf"(?<![\d,.])(?:\d{{1,2}}|two|three|four|five|six|seven|ten) (?!(?:lakh|crore|cr|million|mn|billion|bn)\b)(?:[\w-]+ ){{0,2}}"
    rf"(?:stocks?|shares?|(?:mutual|index|equity) funds?|etfs?) (?:that|which|for|with|near|delivering)",
    r"lakhs? (?:grew|turned|became)|share: .*compared",
)) + r")\b", re.IGNORECASE)
_BUY_NAME = re.compile(r"^(?:buy|sell|accumulate) (?!-?backs?\b)\w", re.IGNORECASE)   # "Buy Infosys, ..."
# A regulator acting on tips is real news, so these words don't count against its headlines.
_REGULATOR = re.compile(r"\b(?:sebi|rbi)\b", re.IGNORECASE)
_REGULATOR_WORDS = re.compile(r"\b(?:gmp|grey market|recommend(?:s|ed)?|(?:stock|trading|market) tips?)\b", re.IGNORECASE)
_MAX_TITLE = 300
# Price-list and quote pages that search returns but that carry no news.
_NOT_NEWS = re.compile(
    r"\b(?:(?:gold|silver|petrol|diesel) (?:rates?|prices?) (?:in [\w ]+ )?today|rates? today in|today'?s? (?:gold|silver) rates?|"
    r"share price today|stock price today|live updates?|check (?:allotment )?status|allotment status|option chain|"
    r"(?:share|stock) price,|(?:18|22|24)k)\b",
    re.IGNORECASE)
# This site republishes months-old company results with a new date.
_SKIPPED_SOURCES = {"scanx.trade"}
_MAX_PER_SOURCE = 2           # so one busy site can't fill a topic


# ── Fetching ─────────────────────────────────────────────────────────────────
def _http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        body = response.read(_MAX_BYTES + 1)
    if len(body) > _MAX_BYTES:
        raise NewsUnavailable("The news feed was larger than expected.")
    return body


def _story_id(title: str) -> str:
    """The same headline always gets the same id, so reopening it never costs a second read."""
    key = re.sub(r"\W+", " ", title.lower()).strip()
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _published(value: str | None) -> datetime | None:
    try:
        when = email.utils.parsedate_to_datetime(value or "")
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def is_suitable(title: str) -> bool:
    """False for trading tips, price predictions and price-list pages."""
    if len(title) > _MAX_TITLE:
        return False
    if _REGULATOR.search(title):
        title = _REGULATOR_WORDS.sub("", title)
    return not (_TIPS.search(title) or _BUY_NAME.search(title) or _NOT_NEWS.search(title))


def parse_feed(xml_bytes: bytes, limit: int = STORIES_PER_TOPIC) -> list[dict]:
    """Turn the RSS feed into stories, newest first, without duplicates or unsuitable headlines."""
    try:
        nodes = ET.fromstring(xml_bytes).findall("./channel/item")
    except ET.ParseError as exc:
        raise NewsUnavailable("The news feed could not be read.") from exc

    stories, seen = [], set()
    for node in nodes:
        title = " ".join((node.findtext("title") or "").split())
        source = " ".join((node.findtext("source") or "").split())
        link = (node.findtext("link") or "").strip()
        if source and title.endswith(f" - {source}"):     # Google adds " - Publisher" to every title
            title = title[: -len(source) - 3].strip()
        story_id = _story_id(title)
        if source.lower() in _SKIPPED_SOURCES:
            continue
        if not title or story_id in seen or not link.startswith("https://") or not is_suitable(title):
            continue
        seen.add(story_id)
        stories.append({"id": story_id, "title": title, "source": source or "Google News", "link": link,
                        "published": _published(node.findtext("pubDate"))})
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    stories.sort(key=lambda story: story["published"] or oldest, reverse=True)
    kept, per_source = [], {}
    for story in stories:
        count = per_source.get(story["source"], 0)
        if count < _MAX_PER_SOURCE:
            per_source[story["source"]] = count + 1
            kept.append(story)
    return kept[:limit]


def fetch_topic(topic: str, fetch=_http_get) -> list[dict]:
    """Stories for one topic. Raises NewsUnavailable if the feed can't be reached or read."""
    query = f"{TOPICS[topic]['query']} when:{LOOKBACK_DAYS}d"
    try:
        body = fetch(_FEED_URL.format(query=urllib.parse.quote(query)))
    except NewsUnavailable:
        raise
    except Exception as exc:
        raise NewsUnavailable("The news feed could not be reached.") from exc
    return parse_feed(body)


# ── Lesson helpers ───────────────────────────────────────────────────────────
def words_to_know(title: str, limit: int = 4) -> list[tuple[str, str]]:
    """(word, meaning) for the market words in a headline, in the order they appear."""
    found = []
    for word, pattern, meaning in _GLOSSARY:
        match = pattern.search(title)
        if match:
            found.append((match.start(), word, meaning))
    return [(word, meaning) for _, word, meaning in sorted(found)[:limit]]


def time_ago(published: datetime | None, now: datetime | None = None) -> str:
    if published is None:
        return "Date not given"
    minutes = int(((now or datetime.now(timezone.utc)) - published).total_seconds() // 60)
    if minutes < 1:
        return "Just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 24 * 60:
        return f"{minutes // 60} h ago"
    days = minutes // (24 * 60)
    return f"{days} day{'s' if days != 1 else ''} ago"


# ── Daily allowance ──────────────────────────────────────────────────────────
def today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def reads_today(progress: dict, today: str | None = None) -> list[str]:
    """Ids of the stories opened today. A new day (India time) starts empty."""
    record = progress.get(PROGRESS_KEY)
    if not isinstance(record, dict) or record.get("date") != (today or today_ist()):
        return []
    ids = record.get("ids")
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def can_open(reads: list[str], story_id: str, has_pass: bool = False) -> bool:
    """A story already opened today is always free to open again."""
    return has_pass or story_id in reads or len(reads) < FREE_STORIES_PER_DAY


def record_read(progress: dict, story_id: str, today: str | None = None) -> bool:
    """Note the story in `progress`. Returns True if something changed and needs saving."""
    today = today or today_ist()
    reads = reads_today(progress, today)
    if story_id in reads:
        return False
    progress[PROGRESS_KEY] = {"date": today, "ids": reads + [story_id]}
    return True
