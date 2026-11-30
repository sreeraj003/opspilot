"""The deterministic calculation engine (Module 13).

Every number the answer layer derives from a result is computed here, from the
actual result values, with ``Decimal``. The model never does arithmetic that is
trusted.

Rules (docs/ANSWER_GENERATION.md section 5):

* Inputs are ``Decimal`` or ``None``. ``None`` is *missing* (a null value or a
  value that is not a number) and is never treated as zero. Zero is a real value.
* Aggregates (sum, average, minimum, maximum) skip missing values and report how
  many were skipped; with no value at all the result is ``missing``.
* Division: a zero or missing denominator gives ``undefined``, never a number.
  A denominator is never invented.
* Precision: sums, differences, minimum and maximum are exact (no rounding).
  Averages and ratios are rounded to ``RATIO_PLACES`` (4) decimal places and
  percentages to ``PERCENT_PLACES`` (2) decimal places, both ``ROUND_HALF_UP``
  (5 rounds away from zero). Display rounding happens only in the formatters.
* Percentage change = (current - previous) / |previous| x 100. Dividing by the
  absolute previous value keeps the sign meaning "up" or "down" when the
  previous value is negative.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation, localcontext
from enum import StrEnum

RATIO_PLACES = 4
PERCENT_PLACES = 2
# Enough significant digits for any value a result can carry (normalised integers and decimals).
_PRECISION = 60


class CalcStatus(StrEnum):
    OK = "ok"
    MISSING = "missing"  # no usable input value
    UNDEFINED = "undefined"  # mathematically undefined (zero or missing denominator)


class Direction(StrEnum):
    INCREASE = "increase"
    DECREASE = "decrease"
    NO_CHANGE = "no_change"
    UNDEFINED = "undefined"


@dataclass(frozen=True, slots=True)
class CalcResult:
    status: CalcStatus
    value: Decimal | None = None
    # Values skipped because they were missing (null or not a number).
    missing_count: int = 0
    # Values used.
    count: int = 0
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == CalcStatus.OK and self.value is not None


@dataclass(frozen=True, slots=True)
class ChangeResult:
    current: Decimal | None
    previous: Decimal | None
    absolute_change: CalcResult
    percentage_change: CalcResult
    direction: Direction


@dataclass(frozen=True, slots=True)
class Contribution:
    index: int
    value: Decimal
    share: CalcResult


@dataclass(frozen=True, slots=True)
class ContributionResult:
    total: CalcResult
    parts: list[Contribution] = field(default_factory=list)


def _ctx() -> Context:
    return Context(prec=_PRECISION, rounding=ROUND_HALF_UP)


def quantize(value: Decimal, places: int) -> Decimal:
    """Round half up to ``places`` decimal places (documented rounding rule)."""
    with localcontext(_ctx()):
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def to_decimal(value: object) -> Decimal | None:
    """A result value as ``Decimal``; ``None`` for null, booleans and anything that is not a finite number.

    Normalised results carry integers as numbers (or exact strings when large), decimals as exact strings and
    floats as numbers. Floats are converted through their shortest text form, so 0.1 stays 0.1.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        number = Decimal(repr(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text or len(text) > 400:
            return None
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None
    else:
        return None
    return number if number.is_finite() else None


def _present(values: Iterable[Decimal | None]) -> tuple[list[Decimal], int]:
    present: list[Decimal] = []
    missing = 0
    for value in values:
        if value is None:
            missing += 1
        else:
            present.append(value)
    return present, missing


def total(values: Sequence[Decimal | None]) -> CalcResult:
    present, missing = _present(values)
    if not present:
        return CalcResult(CalcStatus.MISSING, missing_count=missing, reason="no values")
    with localcontext(_ctx()):
        return CalcResult(CalcStatus.OK, sum(present, Decimal(0)), missing, len(present))


def average(values: Sequence[Decimal | None]) -> CalcResult:
    present, missing = _present(values)
    if not present:
        return CalcResult(CalcStatus.MISSING, missing_count=missing, reason="no values")
    with localcontext(_ctx()):
        value = sum(present, Decimal(0)) / Decimal(len(present))
    return CalcResult(CalcStatus.OK, quantize(value, RATIO_PLACES), missing, len(present))


def minimum(values: Sequence[Decimal | None]) -> CalcResult:
    present, missing = _present(values)
    if not present:
        return CalcResult(CalcStatus.MISSING, missing_count=missing, reason="no values")
    return CalcResult(CalcStatus.OK, min(present), missing, len(present))


def maximum(values: Sequence[Decimal | None]) -> CalcResult:
    present, missing = _present(values)
    if not present:
        return CalcResult(CalcStatus.MISSING, missing_count=missing, reason="no values")
    return CalcResult(CalcStatus.OK, max(present), missing, len(present))


def count(values: Sequence[object]) -> CalcResult:
    """Values that are present (not null). Zero is a count, never missing."""
    present = sum(1 for v in values if v is not None)
    return CalcResult(CalcStatus.OK, Decimal(present), len(values) - present, present)


def absolute_difference(current: Decimal | None, previous: Decimal | None) -> CalcResult:
    """``current - previous`` (exact)."""
    if current is None or previous is None:
        return CalcResult(CalcStatus.MISSING, missing_count=int(current is None) + int(previous is None),
                          reason="a value is missing")
    with localcontext(_ctx()):
        return CalcResult(CalcStatus.OK, current - previous, 0, 2)


def ratio(numerator: Decimal | None, denominator: Decimal | None) -> CalcResult:
    """``numerator / denominator`` rounded to ``RATIO_PLACES``; undefined for a zero or missing denominator."""
    if numerator is None:
        return CalcResult(CalcStatus.MISSING, missing_count=1, reason="numerator is missing")
    if denominator is None:
        return CalcResult(CalcStatus.UNDEFINED, missing_count=1, reason="denominator is missing")
    if denominator == 0:
        return CalcResult(CalcStatus.UNDEFINED, reason="denominator is zero")
    with localcontext(_ctx()):
        value = numerator / denominator
    return CalcResult(CalcStatus.OK, quantize(value, RATIO_PLACES), 0, 2)


def percentage_change(current: Decimal | None, previous: Decimal | None) -> CalcResult:
    """(current - previous) / |previous| x 100, rounded to ``PERCENT_PLACES``; undefined when previous is zero."""
    if current is None or previous is None:
        return CalcResult(CalcStatus.MISSING, missing_count=int(current is None) + int(previous is None),
                          reason="a value is missing")
    if previous == 0:
        return CalcResult(CalcStatus.UNDEFINED, reason="previous value is zero")
    with localcontext(_ctx()):
        value = (current - previous) / abs(previous) * Decimal(100)
    return CalcResult(CalcStatus.OK, quantize(value, PERCENT_PLACES), 0, 2)


def percentage_of(part: Decimal | None, whole: Decimal | None) -> CalcResult:
    """part / whole x 100 (percentage contribution); undefined for a zero or missing whole."""
    if part is None:
        return CalcResult(CalcStatus.MISSING, missing_count=1, reason="part is missing")
    if whole is None:
        return CalcResult(CalcStatus.UNDEFINED, missing_count=1, reason="whole is missing")
    if whole == 0:
        return CalcResult(CalcStatus.UNDEFINED, reason="whole is zero")
    with localcontext(_ctx()):
        value = part / whole * Decimal(100)
    return CalcResult(CalcStatus.OK, quantize(value, PERCENT_PLACES), 0, 2)


def direction_of(change: CalcResult) -> Direction:
    if not change.ok:
        return Direction.UNDEFINED
    assert change.value is not None
    if change.value > 0:
        return Direction.INCREASE
    if change.value < 0:
        return Direction.DECREASE
    return Direction.NO_CHANGE


def compare(current: Decimal | None, previous: Decimal | None) -> ChangeResult:
    """Period-over-period comparison of two actual values."""
    difference = absolute_difference(current, previous)
    return ChangeResult(
        current=current, previous=previous, absolute_change=difference,
        percentage_change=percentage_change(current, previous), direction=direction_of(difference),
    )


def contributions(values: Sequence[Decimal | None]) -> ContributionResult:
    """Each value's share of the total. Only defined when every value is present and not negative.

    Shares of a total that mixes signs, or of an incomplete set, are not meaningful, so they are not produced.
    """
    present, missing = _present(values)
    if missing or not present:
        return ContributionResult(CalcResult(CalcStatus.MISSING, missing_count=missing, reason="values are missing"))
    if any(v < 0 for v in present):
        return ContributionResult(CalcResult(CalcStatus.UNDEFINED, reason="negative values"))
    whole = total(present)
    if not whole.ok or whole.value == 0:
        return ContributionResult(CalcResult(CalcStatus.UNDEFINED, reason="total is zero"))
    parts = [Contribution(i, v, percentage_of(v, whole.value)) for i, v in enumerate(present)]
    return ContributionResult(whole, parts)
