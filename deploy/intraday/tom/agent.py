"""TOM himself: the agent who has the final say on every trade.

* Both lenses agree on BUY or SELL -> TOM confirms only if their combined
  confidence clears ``min_confidence``; otherwise he vetoes.
* The lenses disagree (including one HOLD vs one BUY/SELL) -> TOM breaks the
  tie with his trust weights, and a disagreement lowers his confidence.
* Both say HOLD -> nothing to decide.

No trade can happen without a BUY or SELL from here.
"""

from __future__ import annotations

from tom.minds import DOWN as MINDS_DOWN, UP as MINDS_UP
from tom.models import Action, Decision, DecisionPath, LensView, clamp, sign
from tom.settings import TomSettings

# Confidence is multiplied by this when the lenses disagree.
DISAGREEMENT_PENALTY = 0.8
# A HOLD below this confidence means "no opinion": that lens abstains instead of voting HOLD.
ABSTAIN_CONFIDENCE = 0.2
# A debate's judge can't size a trade as if it were certain.
MAX_DEBATE_CONFIDENCE = 0.9
# The Minds' advisory vote may shift TOM's confidence by at most this much.
MINDS_NUDGE = 0.08


class Tom:
    """TOM's decision rules: the final yes or no on every trade."""
    def decide(self, classical: LensView, behavioural: LensView, settings: TomSettings,
               minds_vote=None) -> Decision:
        """Turn the two lens views into one decision: confirm, veto, tie-break or no signal.

        ``minds_vote`` (optional) is the seven Minds' combined advisory vote. It may
        shift the confidence up or down by at most ``MINDS_NUDGE`` — enough to tip a
        borderline call — but it never changes the lenses' direction and never acts
        when both lenses hold. TOM keeps the final say (DECISIONS #46).
        """
        s = settings.normalised()
        cw, bw = s.classical_weight, s.behavioural_weight

        if classical.action is Action.HOLD and behavioural.action is Action.HOLD:
            return Decision(Action.HOLD, DecisionPath.NO_SIGNAL, 0.0, "Both lenses say hold")

        if classical.action is behavioural.action:
            confidence = cw * classical.confidence + bw * behavioural.confidence
            confidence, note = self._minds_nudge(confidence, classical.action, minds_vote)
            if confidence >= s.min_confidence:
                return Decision(
                    classical.action, DecisionPath.AGREED, round(confidence, 4),
                    f"Both lenses say {classical.action.value}; TOM confirms at {confidence:.0%} confidence{note}",
                    self._size(classical.action, confidence, s),
                )
            return Decision(
                Action.HOLD, DecisionPath.VETOED, round(confidence, 4),
                f"Both lenses say {classical.action.value}, but {confidence:.0%} confidence is below "
                f"TOM's {s.min_confidence:.0%} bar{note}",
            )

        summary = (f"Lenses disagree (classical {classical.action.value}, "
                   f"behavioural {behavioural.action.value})")
        abstaining = self._abstaining(classical, behavioural)
        if abstaining is not None:
            # One lens has no opinion at all, so it shouldn't water down the other.
            # TOM judges the lens that spoke on its own, with the disagreement penalty.
            speaker = behavioural if abstaining is classical else classical
            combined = speaker.score
            confidence = speaker.confidence * DISAGREEMENT_PENALTY
            summary = f"Only the {speaker.lens} lens has a view ({speaker.action.value})"
        else:
            combined = cw * classical.score + bw * behavioural.score
            confidence = (cw * classical.confidence + bw * behavioural.confidence) * DISAGREEMENT_PENALTY
        lean = Action.BUY if sign(combined) > 0 else Action.SELL if sign(combined) < 0 else Action.HOLD
        confidence, note = self._minds_nudge(confidence, lean, minds_vote)

        if lean is not Action.HOLD and abs(combined) >= s.act_threshold and confidence >= s.min_confidence:
            return Decision(
                lean, DecisionPath.TIE_BREAK, round(confidence, 4),
                f"{summary}; TOM sides with {lean.value} (weighted score {combined:+.2f}){note}",
                self._size(lean, confidence, s),
            )
        return Decision(
            Action.HOLD, DecisionPath.TIE_BREAK, round(confidence, 4),
            f"{summary}; weighted score {combined:+.2f} at {confidence:.0%} confidence is too weak, TOM holds{note}",
        )

    def consider_debate(self, rule: Decision, debate, classical: LensView, behavioural: LensView,
                        settings: TomSettings) -> Decision:
        """TOM's final say after a bull-vs-bear debate on a close call.

        The judge may cancel a trade, confirm one, or pick a side, but TOM only
        acts on a BUY/SELL that at least one lens supported, at his confidence bar.
        """
        s = settings.normalised()
        heard = f"Debate judge: {debate.action.value} at {debate.confidence:.0%} ({debate.reason})"
        if debate.action is Action.HOLD:
            return Decision(Action.HOLD, DecisionPath.DEBATE, round(debate.confidence, 4), f"{heard}; TOM holds")
        if debate.action not in (classical.action, behavioural.action):
            return Decision(Action.HOLD, DecisionPath.DEBATE, round(debate.confidence, 4),
                            f"{heard}; no lens supported {debate.action.value}, so TOM holds")
        if debate.confidence < s.min_confidence:
            return Decision(Action.HOLD, DecisionPath.DEBATE, round(debate.confidence, 4),
                            f"{heard}; below TOM's {s.min_confidence:.0%} bar, so TOM holds")
        confidence = min(debate.confidence, MAX_DEBATE_CONFIDENCE)
        return Decision(debate.action, DecisionPath.DEBATE, round(confidence, 4),
                        f"{heard}; TOM acts", self._size(debate.action, confidence, s))

    @staticmethod
    def _abstaining(classical: LensView, behavioural: LensView) -> LensView | None:
        for view in (classical, behavioural):
            if view.action is Action.HOLD and view.confidence < ABSTAIN_CONFIDENCE:
                return view
        return None

    @staticmethod
    def _minds_nudge(confidence: float, action: Action, minds_vote) -> tuple[float, str]:
        """Shift confidence toward or away from the lenses' direction by the Minds' vote.

        Capped at ``MINDS_NUDGE`` and applied only to a BUY/SELL the lenses already
        lean toward, so the vote can tip a borderline call but never flips a clear
        one and never invents a direction of its own. Returns (new confidence, note).
        """
        if minds_vote is None or action not in (Action.BUY, Action.SELL) \
                or getattr(minds_vote, "direction", MINDS_UP) not in (MINDS_UP, MINDS_DOWN):
            return confidence, ""
        agrees = ((action is Action.BUY and minds_vote.direction == MINDS_UP)
                  or (action is Action.SELL and minds_vote.direction == MINDS_DOWN))
        shift = MINDS_NUDGE * minds_vote.strength * (1 if agrees else -1)
        nudged = round(clamp(confidence + shift, 0.0, 1.0), 4)
        word = "agree" if agrees else "disagree"
        return nudged, f"; Minds {word} ({minds_vote.direction} {minds_vote.strength:.0%}): {confidence:.0%}→{nudged:.0%}"

    @staticmethod
    def _size(action: Action, confidence: float, settings: TomSettings) -> float:
        if action is Action.BUY:
            return round(settings.position_fraction * confidence, 4)
        if action is Action.SELL:
            return 1.0   # TOM exits a position fully; partial sells can come later
        return 0.0
