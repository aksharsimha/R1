"""Force broker-rating headlines to the right sign.

The three sentiment models (deberta, distilroberta, finbert) read plain prose
well but misparse analyst-rating jargon: "Strong Sell", "Downgrade" and
"Underperform" all scored *positive* in testing. A real KITEX buy came straight
from a "Kitex Garments Ltd is Rated Strong Sell" headline the ensemble scored
+0.96 -- TOM bought it and stop-lossed out days later.

These phrases carry a fixed meaning no model should get wrong, so when a
headline is clearly a rating call we override the model score with that fixed
polarity. The override is deliberately narrow: only unambiguous broker-rating
phrases trigger it, and the original per-model scores are kept on the item, so
the journal still shows the models were wrong.
"""

from __future__ import annotations

import re
from typing import Optional

# Unambiguous broker-rating phrases -> the sentiment they must carry (-1..+1).
# A stock-news feed is the context, so "overweight"/"underweight" are ratings here.
_RATING_PHRASES: tuple[tuple[str, float], ...] = (
    ("strong sell", -0.90),
    ("strong buy", 0.90),
    ("rated sell", -0.70),
    ("sell rating", -0.70),
    ("rated buy", 0.70),
    ("buy rating", 0.70),
    ("underperform", -0.65),
    ("outperform", 0.65),
    ("underweight", -0.60),
    ("overweight", 0.60),
)
# A robot's daily price recap, not a rating.
_RECAP = re.compile(r"\b(?:out|under)perform(?:s|ed|ing)?\b.{0,24}\b(?:market|competitors|peers|sector|index)|percentage points")


_RATING_WORDS = re.compile(r"\b(?:buy|sell|hold|neutral|accumulate|reduce|rating|rated|stock|shares|target|broker\w*|analysts?|"
                           r"(?:over|under)weight|(?:out|under)perform)\b")


def rating_phrase_sentiment(title: str) -> Optional[float]:
    """Forced sentiment for a broker-rating headline, or ``None`` if it isn't one.

    Scans for unambiguous rating phrases and returns the strongest by magnitude.
    If the strongest positive and negative matches tie (a contradictory
    headline), it returns ``None`` and leaves the call to the models.
    """
    text = (title or "").lower()
    if _RECAP.search(text):
        return 0.0          # "falls Wednesday, still outperforms market" only repeats the day's price: no news either way
    grade = re.search(r"\b(down|up)grade[sd]?\b", text)
    if grade and _RATING_WORDS.search(text):      # "downgraded from strong buy to hold" is a downgrade; "IT system upgrade" is not
        return -0.60 if grade[1] == "down" else 0.60
    matches = [score for phrase, score in _RATING_PHRASES if re.search(rf"\b{phrase}(?:s|ed)?\b", text)]
    if not matches:
        return None
    strongest = max(abs(s) for s in matches)
    top = [s for s in matches if abs(s) == strongest]
    if any(s > 0 for s in top) and any(s < 0 for s in top):
        return None     # contradictory rating phrases; let the models decide
    return top[0]
