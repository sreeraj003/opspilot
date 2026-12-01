"""Cell and date presentation for exports, from the company's conventions (Module 16).

Everything here reuses Module 13/15 formatting: the company currency, locale and
timezone (``FormattingPreferences``) and each column's display format
(``column_format``). Values are never rounded or filled in:

* PDF text shows the exact delivered value with the locale's separators; a
  missing value is shown as an em dash and explained in the document (never 0).
* Spreadsheet cells keep their type (number, date, date-time, boolean, text)
  with a number format; a number with more significant digits than a spreadsheet
  can hold exactly (15) is written as text so no digit is lost.
* CSV keeps the exact delivered text (``csv_cell``), with formula protection.
"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.ai.answers.formatters.values import FormattingPreferences, FormattingType, format_date, format_number
from app.ai.answers.services.calculations import to_decimal
from app.ai.answers.services.result_context import NUMERIC_TYPES, ResultColumn
from app.ai.query_execution.services.execution_service import _csv_cell
from app.ai.visualizations.formatters.columns import column_format

MISSING = "—"  # em dash: "no value", explained in every document that shows it
EXCEL_EXACT_DIGITS = 15
_ZERO_DECIMAL_CURRENCIES = frozenset({"JPY", "KRW", "VND", "CLP", "ISK", "UGX", "XAF", "XOF"})


def csv_cell(value: object) -> str:
    """The exact delivered value as CSV text (Module 12 rules: formula-like text is prefixed with ')."""
    return _csv_cell(value)


def json_text(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


@dataclass(frozen=True, slots=True)
class ColumnPresentation:
    name: str
    data_type: str
    fmt: FormattingType
    numeric: bool
    # Fraction digits shown for the column (the most any value has; never fewer than the value's own).
    places: int


def presentations(columns: list[ResultColumn], rows: list[dict[str, Any]],
                  prefs: FormattingPreferences) -> list[ColumnPresentation]:
    result: list[ColumnPresentation] = []
    for column in columns:
        fmt = column_format(column, prefs)
        numeric = column.data_type in NUMERIC_TYPES
        places = 0
        if numeric:
            for row in rows:
                number = to_decimal(row.get(column.name))
                if number is not None:
                    places = max(places, _places(number))
            if fmt == FormattingType.CURRENCY and prefs.currency not in _ZERO_DECIMAL_CURRENCIES:
                places = max(places, 2)
        result.append(ColumnPresentation(column.name, column.data_type, fmt, numeric, min(places, 12)))
    return result


def _places(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _with_currency(text: str, prefs: FormattingPreferences) -> str:
    code = prefs.currency
    if not code:
        return text
    return f"{text} {code}" if prefs.conventions.currency_after else f"{code} {text}"


def display_text(value: object, column: ColumnPresentation, prefs: FormattingPreferences) -> str:
    """Exact display text for a PDF cell (no rounding; missing is an em dash)."""
    if value is None:
        return MISSING
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json_text(value)
    if column.numeric:
        number = to_decimal(value)
        if number is None:
            return str(value)
        places = max(column.places, _places(number))
        text = format_number(number, prefs, places=places if places != _places(number) else None)
        if column.fmt == FormattingType.PERCENTAGE:
            return text + "%"
        if column.fmt == FormattingType.CURRENCY:
            return _with_currency(text, prefs)
        return text
    if column.data_type == "date" or column.fmt == FormattingType.DATE:
        return format_date(value, prefs) if _parse_date(value) is not None else str(value)
    if column.data_type == "datetime" or column.fmt == FormattingType.DATETIME:
        return datetime_text(value, prefs, suffix=False)  # the column header names the timezone
    return str(value)


def datetime_text(value: object, prefs: FormattingPreferences, *, suffix: bool = True) -> str:
    """A date-time in the company timezone with seconds (naive values are shown as recorded)."""
    parsed = _parse_datetime(value)
    if parsed is None:
        return str(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_zone(prefs.timezone))
        zone = f" ({prefs.timezone})" if suffix else ""
        return f"{format_date(parsed.date(), prefs)} {parsed:%H:%M:%S}{zone}"
    return f"{format_date(parsed.date(), prefs)} {parsed:%H:%M:%S}"


def generated_at_text(moment: datetime, prefs: FormattingPreferences) -> str:
    local = moment.astimezone(_zone(prefs.timezone))
    return f"{format_date(local.date(), prefs)} {local:%H:%M} ({prefs.timezone})"


def _zone(name: str) -> ZoneInfo | Any:
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError):
        return UTC


def _parse_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


# --- spreadsheet cells ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SheetCell:
    value: Any
    number_format: str | None = None
    # True when the value is text that must never be read as a formula.
    text: bool = False


def _date_format(prefs: FormattingPreferences) -> str:
    conventions = prefs.conventions
    sep = conventions.date_separator
    return {"ymd": f"yyyy{sep}mm{sep}dd", "dmy": f"dd{sep}mm{sep}yyyy", "mdy": f"mm{sep}dd{sep}yyyy"}[
        conventions.date_order]


def number_format(column: ColumnPresentation, prefs: FormattingPreferences) -> str:
    """An Excel number format. Separators follow the reader's spreadsheet locale; the pattern sets precision."""
    pattern = "#,##0" + ("." + "0" * column.places if column.places else "")
    if column.fmt == FormattingType.PERCENTAGE:
        return pattern + '"%"'  # values are percentage points: 12.5 means 12.5 %
    if column.fmt == FormattingType.CURRENCY and prefs.currency:
        return f'{pattern} "{prefs.currency}"' if prefs.conventions.currency_after else f'"{prefs.currency}" {pattern}'
    return pattern


def sheet_cell(value: object, column: ColumnPresentation, prefs: FormattingPreferences) -> SheetCell:
    if value is None:
        return SheetCell(None)
    if isinstance(value, bool):
        return SheetCell(value)
    if isinstance(value, (dict, list)):
        return SheetCell(json_text(value), text=True)
    if column.numeric:
        number = to_decimal(value)
        if number is None:
            return SheetCell(str(value), text=True)
        digits = len(number.as_tuple().digits)
        if digits > EXCEL_EXACT_DIGITS:
            return SheetCell(format(number, "f"), text=True)  # kept exact as text
        try:
            native: int | float = int(number) if number == number.to_integral_value() and _places(number) == 0 \
                else float(number)
        except (InvalidOperation, OverflowError, ValueError):
            return SheetCell(format(number, "f"), text=True)
        return SheetCell(native, number_format(column, prefs))
    if column.data_type == "date":
        parsed = _parse_date(value)
        return SheetCell(parsed, _date_format(prefs)) if parsed is not None else SheetCell(str(value), text=True)
    if column.data_type == "datetime":
        parsed = _parse_datetime(value)
        if parsed is None:
            return SheetCell(str(value), text=True)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(_zone(prefs.timezone)).replace(tzinfo=None)
        return SheetCell(parsed, _date_format(prefs) + " hh:mm:ss")
    return SheetCell(str(value), text=True)


def excel_digits_exceeded(rows: list[dict[str, Any]], columns: list[ColumnPresentation]) -> bool:
    for column in columns:
        if not column.numeric:
            continue
        for row in rows:
            number = to_decimal(row.get(column.name))
            if number is not None and len(number.as_tuple().digits) > EXCEL_EXACT_DIGITS:
                return True
    return False
