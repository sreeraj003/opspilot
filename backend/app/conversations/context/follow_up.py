"""Deterministic follow-up detection.

Decides whether a message refers to earlier turns ("compare it with the previous
month", "now show only the electronics category") or is a new, standalone
question. Only a follow-up gets conversation context; a new question is
interpreted exactly as on the question page, so history can never change its
meaning. The model still makes the final reading of a follow-up (it sees the
earlier interpretation and may decide the question is new after all), but it
never receives history the backend did not choose to give it.

The rules are plain word patterns with documented reasons, so the decision is
testable and explainable in the message details.
"""

import re
from dataclasses import dataclass

_PRONOUN = re.compile(r"\b(it|its|them|they|those|these|that one|this one|the same)\b", re.IGNORECASE)
_REFERENCE = re.compile(
    r"\b(same (period|month|quarter|year|week|metric|measure|time|filter|data)"
    r"|previous (one|period|result|answer)|prior period|that (category|region|product|customer|metric|period"
    r"|month|quarter|year|segment|segment|team|channel|store|country|city|list|number|figure|result)"
    r"|those (categories|regions|products|customers|months|results|numbers)"
    r"|(compare|compared|comparison)( it| that| this| them)?( with| to| against)? (the )?(previous|prior|last|same))\b",
    re.IGNORECASE,
)
_CONTINUATION = re.compile(
    r"^\s*(and|also|now|then|instead|but|only|just|same|again|what about|how about|and what about|compare|"
    r"break (it|that|this|them) down|show (only|just|me only)|filter|exclude|include|sort|split|group|drill|"
    r"limit|top \d+ (of|from) (them|those)|by (month|week|quarter|year|day|region|category|product))\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[A-Za-z0-9]+")
SHORT_FOLLOW_UP_WORDS = 4


@dataclass(frozen=True, slots=True)
class FollowUpDecision:
    is_follow_up: bool
    reasons: tuple[str, ...] = ()


def classify_follow_up(message: str, *, has_previous_turn: bool) -> FollowUpDecision:
    """Whether ``message`` refers to the conversation. Without a usable previous turn it never does."""
    if not has_previous_turn:
        return FollowUpDecision(False, ("no_previous_turn",))
    reasons: list[str] = []
    if _PRONOUN.search(message):
        reasons.append("pronoun_reference")
    if _REFERENCE.search(message):
        reasons.append("explicit_reference")
    if _CONTINUATION.search(message):
        reasons.append("continuation")
    if len(_WORD.findall(message)) <= SHORT_FOLLOW_UP_WORDS:
        reasons.append("short_message")
    return FollowUpDecision(bool(reasons), tuple(reasons))
