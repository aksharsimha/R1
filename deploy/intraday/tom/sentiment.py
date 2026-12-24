"""News sentiment for TOM: DeBERTa-v3 plus two mandatory checker models.

Every headline is scored by all three models, every time:

    mrm8488/deberta-v3-ft-financial-news-sentiment-analysis (main)     weight 0.80
    mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis   weight 0.10
    ProsusAI/finbert                                                   weight 0.10

Each model gives P(positive), P(negative), P(neutral); its score is
P(positive) - P(negative), so -1..+1. The final score is the weighted average
of the models that worked. If one fails, the others' weights are scaled up to
cover it (that's the fallback). If all three fail, ``score`` returns ``None`` and
the caller keeps the old keyword score.

These weights are only the starting split. The live split is in TOM's settings
(``TomSettings.sentiment_*``): the lenses recompute each story's score from the
three raw scores with it, and the Coach can move it every 3 trading days.

The lenses see more than the final number. Each ``EnsembleScore`` carries every
model's score and an agreement figure, so a lens can lower its confidence when
the models disagree about a headline.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

log = logging.getLogger("tom.sentiment")

_MAX_TOKENS = 256          # headlines are short; this keeps CPU time low
_CACHE_SIZE = 4096         # remembered texts per model, so re-reading a headline is free


@dataclass(frozen=True)
class ModelSpec:
    """One news model: its short key, Hugging Face id and starting weight."""
    key: str        # short name used in journals and lens reasons
    hf_name: str    # Hugging Face model id
    weight: float


MODELS: tuple[ModelSpec, ...] = (
    ModelSpec("deberta", "mrm8488/deberta-v3-ft-financial-news-sentiment-analysis", 0.80),
    ModelSpec("distilroberta", "mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis", 0.10),
    ModelSpec("finbert", "ProsusAI/finbert", 0.10),
)
# Licences (Hugging Face model cards, checked 2026-12-03):
#   deberta-v3 (mrm8488)        MIT         -> main model since 2026-12-03 (swapped in for FinBERT)
#   distilroberta (mrm8488)     Apache-2.0
#   ProsusAI/finbert            CC BY-NC-SA 4.0 -> NON-COMMERCIAL only; drop before paid QUEST
# yiyanghkust/finbert-tone was tried and dropped: no licence, and its config doesn't load in transformers 5.


@dataclass(frozen=True)
class EnsembleScore:
    """One headline's final score, each model's own score and how much they agree."""
    score: float                       # weighted final score, -1..+1
    per_model: dict[str, float]        # every model that worked, by key
    agreement: float                   # 1.0 = all models gave the same score, 0.0 = opposite extremes

    @property
    def models_used(self) -> int:
        """How many models actually scored this headline."""
        return len(self.per_model)


def _load_transformers_pipeline(model_name: str):
    from transformers import pipeline
    return pipeline("text-classification", model=model_name, tokenizer=model_name)


class SentimentModel:
    """One Hugging Face sentiment model, loaded lazily, with its own cache."""

    def __init__(self, model_name: str, loader: Callable = _load_transformers_pipeline):
        self.model_name = model_name
        self._loader = loader
        self._pipeline = None
        self._failed: Optional[str] = None
        self._lock = threading.Lock()          # one inference at a time; pipelines aren't thread-safe
        self._cache: OrderedDict[str, float] = OrderedDict()

    @property
    def status(self) -> str:
        """loaded, unavailable (with the reason) or not loaded yet."""
        if self._pipeline is not None:
            return "loaded"
        if self._failed:
            return f"unavailable: {self._failed}"
        return "not loaded yet"

    def score(self, texts: Sequence[str]) -> Optional[list[float]]:
        """Score per text in -1..+1, or None if this model can't be used."""
        if not texts:
            return []
        with self._lock:
            if not self._load():
                return None
            keys = [hashlib.sha1(t.encode("utf-8")).hexdigest() for t in texts]
            got = {k: self._cache[k] for k in keys if k in self._cache}   # snapshot: the cache may evict mid-batch
            missing = list({k: t for k, t in zip(keys, texts) if k not in got}.items())
            if missing:
                try:
                    outputs = self._pipeline([t for _, t in missing], top_k=None, truncation=True,
                                             max_length=_MAX_TOKENS)
                except Exception as exc:     # a bad batch must not take TOM down
                    log.warning("%s inference failed: %s", self.model_name, exc)
                    return None
                for (key, _), labels in zip(missing, outputs):
                    probs = {item["label"].lower(): float(item["score"]) for item in labels}
                    if "positive" not in probs and "negative" not in probs:
                        self._failed = f"unexpected labels {sorted(probs)}"
                        self._pipeline = None
                        return None
                    val = probs.get("positive", 0.0) - probs.get("negative", 0.0)
                    self._remember(key, val); got[key] = val
            return [got[k] for k in keys]

    def _load(self) -> bool:
        if self._pipeline is not None:
            return True
        if self._failed:
            return False
        try:
            self._pipeline = self._loader(self.model_name)
            log.info("%s loaded", self.model_name)
            return True
        except Exception as exc:
            self._failed = f"{type(exc).__name__}: {exc}"[:200]
            log.warning("%s unavailable: %s", self.model_name, self._failed)
            return False

    def _remember(self, key: str, value: float) -> None:
        self._cache[key] = round(value, 4)
        self._cache.move_to_end(key)
        while len(self._cache) > _CACHE_SIZE:
            self._cache.popitem(last=False)


class SentimentEnsemble:
    """Runs every news model on every headline and blends their scores."""
    def __init__(self, specs: Sequence[ModelSpec] = MODELS, loader: Callable = _load_transformers_pipeline):
        self.specs = tuple(specs)
        self.models = {spec.key: SentimentModel(spec.hf_name, loader) for spec in self.specs}

    @property
    def status(self) -> str:
        """Each model's status, for the logs and the tab."""
        return ", ".join(f"{key}: {model.status}" for key, model in self.models.items())

    def score(self, texts: Sequence[str]) -> Optional[list[EnsembleScore]]:
        """Score headlines with every model; None only if all of them fail."""
        if not texts:
            return []
        results: dict[str, list[float]] = {}
        for spec in self.specs:                     # mandatory: every model is asked, every time
            scores = self.models[spec.key].score(texts)
            if scores is not None:
                results[spec.key] = scores
        if not results:
            return None

        weights = {spec.key: spec.weight for spec in self.specs if spec.key in results}
        total_weight = sum(weights.values())
        combined = []
        for i in range(len(texts)):
            per_model = {key: scores[i] for key, scores in results.items()}
            final = sum(weights[k] * v for k, v in per_model.items()) / total_weight
            spread = max(per_model.values()) - min(per_model.values())
            combined.append(EnsembleScore(round(final, 4), per_model, round(1.0 - spread / 2.0, 4)))
        return combined


_shared: Optional[SentimentEnsemble] = None
_shared_lock = threading.Lock()


def shared_ensemble() -> SentimentEnsemble:
    """One ensemble per process, so each model is loaded at most once."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = SentimentEnsemble()
        return _shared
