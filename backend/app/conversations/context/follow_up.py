"""Deterministic follow-up detection.

Decides whether a message clearly refers to earlier turns ("compare it with the
previous month", "now show only the electronics category", "which region had
the most?"). Plain word patterns with documented reasons, so the decision is
testable and explainable in the message details.

The decision is a hint, not a gate: managers ask follow-ups in many ways no
pattern list covers ("why is Kerala so low", "which customer was the biggest
contributor?"). When a recent turn exists, the context builder also gives the
model a compact summary of the conversation for a message these patterns call
new, marked as probably new, and the model decides whether the message leans on
it (see ``CONVERSATION_RULES``). It never receives history the backend did not
choose to give it.
"""

import re
from dataclasses import dataclass

_TIME_WORD = r"(year|month|week|quarter|day|time|morning|evening|fiscal|financial|fy|season|period)"
_PRONOUN = re.compile(
    r"\b(it|its|them|they|their|those|these|the same|the (first|second|third|top|last|bottom) one)\b"
    # "that"/"this" as a reference ("break that by region", "why is this low?"), not "this year" or "customers that"
    rf"|\b(of|in|on|for|from|with|to|compare|break|show|split|sort|filter|is|was|about|do|does|did|redo|repeat|chart|plot|explain)"
    rf"\s+(that|this)\b(?!\s+{_TIME_WORD})"
    r"|\b(that|this)(\s+one)?\s*[?.!]*$",
    re.IGNORECASE)
# A superlative or comparison with nothing to rank: "which region had the most?", "who was the biggest contributor?".
_DANGLING = re.compile(
    r"\bthe (most|least|highest|lowest|biggest|smallest|largest|best|worst|top|bottom)\s*[?.!]*$"
    r"|\b(biggest contributor|main driver|instead|over time"
    r"|as an? (chart|graph|table|trend|list|percentage|share)|in (a )?(chart|graph|table) form"
    r"|(monthly|weekly|daily|quarterly|yearly) (trend|breakdown|split))\b"
    r"|\b(why|how come)\b.*\b(low|high|drop|dropped|fall|fell|rise|rose|grow|grew|increase|increased|decrease"
    r"|decreased|different)\b",
    re.IGNORECASE,
)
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
    if _DANGLING.search(message.strip()):
        reasons.append("incomplete_on_its_own")
    if len(_WORD.findall(message)) <= SHORT_FOLLOW_UP_WORDS:
        reasons.append("short_message")
    return FollowUpDecision(bool(reasons), tuple(reasons))
