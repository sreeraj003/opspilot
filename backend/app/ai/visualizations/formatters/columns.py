"""Display formats for result columns, from the company's conventions (Module 15).

Formats are decided from the column's classified role and type (Module 13
``classify_columns``) and the company's currency, locale and timezone
(``FormattingPreferences``). No currency is assumed: a currency format is used
only when a currency is configured, otherwise amounts are plain numbers.
Formatting is presentation only; the raw values are never changed.
"""

import re
from decimal import Decimal

from app.ai.answers.formatters.values import FormattingPreferences, FormattingType, format_value
from app.ai.answers.services.calculations import to_decimal
from app.ai.answers.services.result_context import ColumnRole, ResultColumn, ResultTable, norm
from app.ai.visualizations.schemas.config import ColumnFormat, FormattingSpec

_PERCENT_WORDS = ("percent", "pct", "percentage", "share", "rate", "ratio_pct", "margin_pct")
_PERCENT_RE = re.compile(r"(^|_)(" + "|".join(_PERCENT_WORDS) + r")($|_)")


def is_percentage(column: ResultColumn) -> bool:
    return column.role == ColumnRole.MEASURE and bool(_PERCENT_RE.search(norm(column.name)))


def column_format(column: ResultColumn, prefs: FormattingPreferences) -> FormattingType:
    if is_percentage(column):
        return FormattingType.PERCENTAGE
    if column.formatting == FormattingType.CURRENCY and not prefs.currency:
        return FormattingType.DECIMAL
    return column.formatting


def _decimals(column: ResultColumn, table: ResultTable, fmt: FormattingType, prefs: FormattingPreferences) -> int | None:
    if fmt in (FormattingType.INTEGER, FormattingType.COUNT):
        values = [v for v in table.numbers(column.name) if v is not None]
        return 0 if all(v == v.to_integral_value() for v in values) else None
    if fmt == FormattingType.CURRENCY:
        return 0 if prefs.currency in {"JPY", "KRW", "VND", "CLP", "ISK", "UGX", "XAF", "XOF"} else 2
    if fmt == FormattingType.PERCENTAGE:
        return 1
    if fmt == FormattingType.DECIMAL:
        places = [_places(v) for v in table.numbers(column.name) if v is not None]
        return min(max(places), 4) if places else None
    return None


def _places(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 2


def formatting_spec(table: ResultTable, prefs: FormattingPreferences, columns: list[str]) -> FormattingSpec:
    """Company conventions plus the display format of each named column."""
    formats: list[ColumnFormat] = []
    for name in dict.fromkeys(columns):
        column = table.column(name)
        if column is None:
            continue
        fmt = column_format(column, prefs)
        formats.append(ColumnFormat(column=name, format=fmt, decimals=_decimals(column, table, fmt, prefs)))
    return FormattingSpec(locale=prefs.locale, currency=prefs.currency, timezone=prefs.timezone, columns=formats)


def display(value: object, fmt: FormattingType, prefs: FormattingPreferences) -> str:
    """Display text for one value; ``None`` is "no value", never zero. Percent columns hold percentage points."""
    if fmt == FormattingType.PERCENTAGE and value is not None:
        number = to_decimal(value)
        if number is not None:
            return format_value(number, FormattingType.PERCENTAGE, prefs)
    return format_value(value, fmt, prefs)


def exact_text(value: object) -> str | None:
    """The cell exactly as delivered, as text (Module 12 keeps decimals as exact strings)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)
