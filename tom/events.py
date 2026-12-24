"""Turns a pile of headlines into distinct events, and spots stories about relatives.

Why: on 4 Dec 2026 TOM bought ITC on eight stories, six of which were the same
ITC Infotech merger, several really about the other company's share price.

* ``group_events``: headlines that share most of their meaningful words are one
  event. It counts once, dated from the first time it appeared.
* ``relative_penalty``: a headline that only mentions a subsidiary or namesake
  ("ITC Infotech", "HDFC Life") counts for much less than one about the company.
  This is a hand-kept list, so it only catches the names written down here.
"""

from __future__ import annotations

import re
from dataclasses import replace

from tom.models import NewsItem

# Two headlines are the same event when they share at least this many meaningful
# words, and those cover at least this share of the shorter headline's words.
_MIN_SHARED_WORDS = 3
_MIN_OVERLAP = 0.35
# A story that only names a relative keeps this much of its relevance.
RELATIVE_RELEVANCE = 0.3

_STOPWORDS = frozenset(
    "a an and as at after before by for from in into is its of on or over the to up with will amid this that "
    "share shares stock stocks price today news nse bse india indian ltd limited here what why how says said "
    "jump jumps surge surges rally rallies rise rises fall falls drop drops gain gains slip slips nearly more than".split()
)

# Symbol -> (names that mean the company itself, names of subsidiaries and namesakes)
RELATIVES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "ITC": (("itc",), ("itc infotech", "itc hotels")),
    "HDFCBANK": (("hdfc bank", "hdfc"), ("hdfc life", "hdfc amc", "hdfc ergo", "hdfc securities")),
    "ICICIBANK": (("icici bank", "icici"), ("icici prudential", "icici lombard", "icici securities")),
    "SBIN": (("state bank of india", "sbi"), ("sbi life", "sbi card", "sbi mutual", "sbi funds", "sbi general")),
    "KOTAKBANK": (("kotak mahindra bank", "kotak bank", "kotak"),
                  ("kotak neo", "kotak securities", "kotak life", "kotak mutual", "kotak institutional")),
    "BAJFINANCE": (("bajaj finance", "bajaj"), ("bajaj auto", "bajaj finserv", "bajaj housing", "bajaj holdings")),
    "RELIANCE": (("reliance industries", "reliance", "ril"),
                 ("reliance power", "reliance infrastructure", "reliance infra", "reliance capital")),
    "LT": (("larsen & toubro", "larsen and toubro", "l&t"), ("l&t technology", "l&t finance", "ltimindtree")),
    "AXISBANK": (("axis bank", "axis"), ("axis securities", "axis mutual", "axis capital")),
}


def relative_penalty(symbol: str, title: str) -> float:
    """1.0 for a story naming the company itself, ``RELATIVE_RELEVANCE`` if it only names a relative."""
    if symbol not in RELATIVES:
        return 1.0
    own, others = RELATIVES[symbol]
    text = " " + re.sub(r"\s+", " ", title.lower()) + " "
    found_relative = False
    for name in others:
        pattern = rf"(?<![\w&]){re.escape(name)}(?![\w&])"
        if re.search(pattern, text):
            found_relative = True
            text = re.sub(pattern, " ", text)
    if not found_relative:
        return 1.0
    if any(re.search(rf"(?<![\w&]){re.escape(name)}(?![\w&])", text) for name in own):
        return 1.0
    return RELATIVE_RELEVANCE


def _words(title: str, ignore: set[str]) -> set[str]:
    words = re.findall(r"[a-z0-9&]+", title.lower().replace("’s", "").replace("'s", ""))
    return {w for w in words if len(w) > 2 and w not in _STOPWORDS and w not in ignore}


def _same_event(a: set[str], b: set[str]) -> bool:
    shared = len(a & b)
    return shared >= _MIN_SHARED_WORDS and shared / max(1, min(len(a), len(b))) >= _MIN_OVERLAP


def group_events(symbol: str, items: list[NewsItem]) -> list[NewsItem]:
    """One NewsItem per distinct event, oldest first.

    The event's sentiment (and each model's score) is the relevance-weighted
    average of its headlines; its relevance is the strongest headline's; its
    time is when it first appeared; ``story_count`` says how many headlines it had.
    """
    own, _others = RELATIVES.get(symbol, ((symbol.lower(),), ()))
    ignore = {w for name in own for w in name.split()} | {symbol.lower()}
    ordered = sorted(items, key=lambda n: (n.published_at is None, n.published_at))
    groups: list[tuple[list[set[str]], list[NewsItem]]] = []
    for item in ordered:
        words = _words(item.title, ignore)
        for seen, members in groups:
            if any(_same_event(words, other) for other in seen):
                seen.append(words)
                members.append(item)
                break
        else:
            groups.append(([words], [item]))
    return [_merge(symbol, members) for _seen, members in groups]


def _merge(symbol: str, members: list[NewsItem]) -> NewsItem:
    weighted = [(max(m.relevance * relative_penalty(symbol, m.title), 0.0), m) for m in members]
    total = sum(w for w, _ in weighted)

    def average(values: list[float]) -> float:
        if total <= 0:
            return sum(values) / len(values)
        return sum(w * v for (w, _), v in zip(weighted, values)) / total

    keys = [k for k, _ in members[0].model_scores
            if all(k in dict(m.model_scores) for m in members)]
    lead = max(weighted, key=lambda pair: pair[0])[1]
    return replace(
        lead,
        sentiment=round(average([m.sentiment for m in members]), 4),
        relevance=round(max(w for w, _ in weighted), 4),
        published_at=members[0].published_at,
        model_scores=tuple((k, round(average([dict(m.model_scores)[k] for m in members]), 4)) for k in keys),
        agreement=round(average([m.agreement for m in members]), 4),
        story_count=sum(m.story_count for m in members),
    )
