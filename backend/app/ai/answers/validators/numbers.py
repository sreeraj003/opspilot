"""Finding and matching numbers in model text (Module 13).

``extract_numbers`` finds every numeric claim in a sentence: plain numbers,
numbers with thousands separators in the company's locale, decimals,
percentages and scaled numbers ("1.4 million", "142K"). Digits inside words or
identifiers (``Q3``, ``2026-10`` as a whole period label) are read as numbers
too, so a period label is accepted only when it appears in the data.

``matches`` decides whether a claimed number is a reported value: the claim
must equal the reference value rounded to the precision the claim was written
with (half a unit of its last digit, scaled by its suffix). "13.6%" matches
13.5593, "142K" matches 142000, "about 14%" matches 13.56; "25%" does not
match 13.56.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.ai.answers.formatters.values import LocaleConventions

_SCALES = {
    "k": Decimal(10) ** 3, "thousand": Decimal(10) ** 3,
    "m": Decimal(10) ** 6, "mn": Decimal(10) ** 6, "million": Decimal(10) ** 6, "millions": Decimal(10) ** 6,
    "b": Decimal(10) ** 9, "bn": Decimal(10) ** 9, "billion": Decimal(10) ** 9, "billions": Decimal(10) ** 9,
    "trillion": Decimal(10) ** 12, "lakh": Decimal(10) ** 5, "lakhs": Decimal(10) ** 5,
    "crore": Decimal(10) ** 7, "crores": Decimal(10) ** 7,
}


@dataclass(frozen=True, slots=True)
class NumberClaim:
    text: str
    start: int
    end: int
    value: Decimal
    # Half a unit of the last written digit, scaled: the rounding a writer may have applied.
    tolerance: Decimal
    is_percent: bool
    negative: bool


def _pattern(conventions: LocaleConventions) -> re.Pattern[str]:
    group = re.escape(conventions.group)
    decimal = re.escape(conventions.decimal)
    groups = "|".join(sorted({group, ",", r" ", r" "} - {decimal}, key=len, reverse=True))
    number = rf"\d{{1,3}}(?:(?:{groups})\d{{2,3}})+(?:{decimal}\d+)?|\d+(?:{decimal}\d+)?"
    if decimal != r"\.":
        number += r"|\d+\.\d+"
    scale = "|".join(sorted(_SCALES, key=len, reverse=True))
    return re.compile(
        rf"(?P<sign>[-−+])?(?P<number>{number})(?:\s?(?P<pct>%|percent\b|per cent\b)|\s?(?P<scale>(?:{scale})\b))?",
        re.IGNORECASE,
    )


_CACHE: dict[LocaleConventions, re.Pattern[str]] = {}


def extract_numbers(text: str, conventions: LocaleConventions) -> list[NumberClaim]:
    pattern = _CACHE.setdefault(conventions, _pattern(conventions))
    claims: list[NumberClaim] = []
    for match in pattern.finditer(text):
        raw = match.group("number")
        start = match.start()
        # A sign directly after a letter or digit is a hyphen ("2026-10", "Q-3"), not a minus.
        sign = match.group("sign")
        if sign and start > 0 and (text[start - 1].isalnum()):
            sign = None
            start += 1
        if sign == "+":
            sign = None
        digits = raw
        for separator in {conventions.group, ",", " ", " "} - {conventions.decimal}:
            # Only grouped numbers ("1,234,567") contain group separators here.
            if separator in digits and re.fullmatch(rf"\d{{1,3}}(?:{re.escape(separator)}\d{{2,3}})+(?:\D\d+)?", digits):
                digits = digits.replace(separator, "")
        if conventions.decimal != "." and conventions.decimal in digits:
            digits = digits.replace(conventions.decimal, ".")
        try:
            value = Decimal(digits)
        except InvalidOperation:
            continue
        places = len(digits.split(".", 1)[1]) if "." in digits else 0
        tolerance = Decimal(5) * Decimal(10) ** (-(places + 1))
        scale_word = (match.group("scale") or "").lower()
        if scale_word:
            factor = _SCALES[scale_word]
            value *= factor
            tolerance *= factor
        if sign:
            value = -value
        claims.append(NumberClaim(
            text=text[start:match.end()], start=start, end=match.end(), value=value, tolerance=tolerance,
            is_percent=bool(match.group("pct")), negative=bool(sign),
        ))
    return claims


def matches(claim: NumberClaim, reference: Decimal, *, allow_absolute: bool = True) -> bool:
    """The claim equals ``reference`` at the precision it was written with (or its magnitude, for changes)."""
    if abs(claim.value - reference) <= claim.tolerance:
        return True
    return allow_absolute and abs(abs(claim.value) - abs(reference)) <= claim.tolerance


def numbers_in_label(text: str) -> list[Decimal]:
    """Every digit run in a text value (period labels, dates, category names)."""
    return [Decimal(part) for part in re.findall(r"\d{1,30}", text)]
