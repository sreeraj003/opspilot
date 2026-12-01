"""Bounded date ranges for audit search and usage monitoring (Module 17).

Every query over audit or usage records is limited to a date range, so no
request aggregates an unbounded history. Missing ends get defaults; a range that
is reversed, in the far future or longer than the allowed span is refused.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.exceptions import InvalidInputError


class DateRangeError(InvalidInputError):
    code = "INVALID_DATE_RANGE"


@dataclass(frozen=True, slots=True)
class DateRange:
    start: datetime
    end: datetime

    @property
    def days(self) -> float:
        return (self.end - self.start).total_seconds() / 86400


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def resolve_range(
    date_from: datetime | None,
    date_to: datetime | None,
    *,
    default_days: int,
    max_days: int,
    now: datetime | None = None,
) -> DateRange:
    now = now or datetime.now(UTC)
    end = _aware(date_to) if date_to is not None else now
    start = _aware(date_from) if date_from is not None else end - timedelta(days=default_days)
    if end > now + timedelta(days=1):
        raise DateRangeError("The end of the date range must not be in the future.")
    if start >= end:
        raise DateRangeError("The start of the date range must be before its end.")
    if end - start > timedelta(days=max_days):
        raise DateRangeError(f"The date range must not be longer than {max_days} days.")
    return DateRange(start, end)
