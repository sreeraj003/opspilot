"""Deterministic, locale-aware value formatting (Module 13).

Formatting produces display text only; the underlying value is never changed
(the answer keeps the exact value next to its display text). The company's
conventions come from ``FormattingPreferences`` (currency, locale, timezone),
never from an assumption such as INR or a fixed date format.

Supported locales use a small, documented table of conventions (decimal and
group separators, grouping style, currency placement). Any other locale falls
back to its language's conventions, then to ``en-US`` separators; the browser
formats with ``Intl`` and the full locale.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from app.ai.answers.services.calculations import quantize, to_decimal

DEFAULT_LOCALE = "en-US"


class FormattingType(StrEnum):
    CURRENCY = "currency"
    PERCENTAGE = "percentage"
    INTEGER = "integer"
    DECIMAL = "decimal"
    COUNT = "count"
    DATE = "date"
    DATETIME = "datetime"
    TEXT = "text"


@dataclass(frozen=True, slots=True)
class LocaleConventions:
    decimal: str
    group: str
    # "standard": groups of three; "indian": 3 then 2 (12,34,567).
    grouping: str = "standard"
    # Currency code before ("USD 1,234.50") or after ("1.234,50 EUR") the number.
    currency_after: bool = False
    # Day-month-year order for dates: "ymd", "dmy" or "mdy".
    date_order: str = "ymd"
    date_separator: str = "-"


_CONVENTIONS: dict[str, LocaleConventions] = {
    "en-US": LocaleConventions(".", ",", date_order="mdy", date_separator="/"),
    "en-GB": LocaleConventions(".", ",", date_order="dmy", date_separator="/"),
    "en-IN": LocaleConventions(".", ",", grouping="indian", date_order="dmy", date_separator="/"),
    "en-AU": LocaleConventions(".", ",", date_order="dmy", date_separator="/"),
    "en-CA": LocaleConventions(".", ",", date_order="ymd", date_separator="-"),
    "en-AE": LocaleConventions(".", ",", date_order="dmy", date_separator="/"),
    "en-SG": LocaleConventions(".", ",", date_order="dmy", date_separator="/"),
    "hi-IN": LocaleConventions(".", ",", grouping="indian", date_order="dmy", date_separator="/"),
    "de-DE": LocaleConventions(",", ".", currency_after=True, date_order="dmy", date_separator="."),
    "fr-FR": LocaleConventions(",", " ", currency_after=True, date_order="dmy", date_separator="/"),
    "es-ES": LocaleConventions(",", ".", currency_after=True, date_order="dmy", date_separator="/"),
    "it-IT": LocaleConventions(",", ".", currency_after=True, date_order="dmy", date_separator="/"),
    "nl-NL": LocaleConventions(",", ".", date_order="dmy", date_separator="-"),
    "pt-BR": LocaleConventions(",", ".", date_order="dmy", date_separator="/"),
    "ja-JP": LocaleConventions(".", ",", date_order="ymd", date_separator="/"),
    "zh-CN": LocaleConventions(".", ",", date_order="ymd", date_separator="/"),
}
_LANGUAGE_DEFAULTS = {"en": "en-US", "de": "de-DE", "fr": "fr-FR", "es": "es-ES", "it": "it-IT", "nl": "nl-NL",
                      "pt": "pt-BR", "ja": "ja-JP", "zh": "zh-CN", "hi": "hi-IN"}
# Currencies without minor units in everyday display.
_ZERO_DECIMAL_CURRENCIES = frozenset({"JPY", "KRW", "VND", "CLP", "ISK", "UGX", "XAF", "XOF"})

LARGE_NUMBER_THRESHOLD = Decimal(1_000_000)


def conventions_for(locale: str) -> LocaleConventions:
    if locale in _CONVENTIONS:
        return _CONVENTIONS[locale]
    language = locale.split("-", 1)[0].lower()
    return _CONVENTIONS.get(_LANGUAGE_DEFAULTS.get(language, DEFAULT_LOCALE), _CONVENTIONS[DEFAULT_LOCALE])


@dataclass(frozen=True, slots=True)
class FormattingPreferences:
    """The company's display conventions. ``currency`` is an ISO 4217 code or ``None`` (not configured)."""

    locale: str = DEFAULT_LOCALE
    currency: str | None = None
    timezone: str = "UTC"

    @property
    def conventions(self) -> LocaleConventions:
        return conventions_for(self.locale)

    def as_dict(self) -> dict[str, str | None]:
        return {"locale": self.locale, "currency": self.currency, "timezone": self.timezone}


def _group(digits: str, conventions: LocaleConventions) -> str:
    if len(digits) <= 3:
        return digits
    if conventions.grouping == "indian":
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        return conventions.group.join([*parts, tail])
    parts = []
    while len(digits) > 3:
        parts.insert(0, digits[-3:])
        digits = digits[:-3]
    parts.insert(0, digits)
    return conventions.group.join(parts)


def format_number(value: Decimal, prefs: FormattingPreferences, *, places: int | None = None) -> str:
    """Group digits and use the locale's separators. ``places`` rounds for display only (half up)."""
    conventions = prefs.conventions
    shown = quantize(value, places) if places is not None else value
    text = format(shown, "f")
    negative = text.startswith("-")
    text = text.lstrip("-")
    whole, _, fraction = text.partition(".")
    grouped = _group(whole, conventions)
    result = grouped + (conventions.decimal + fraction if fraction else "")
    if negative and (shown != 0):
        result = "-" + result
    return result


def _places_for(value: Decimal, default: int = 2) -> int:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        return default
    return max(0, min(-exponent, 6))


def format_value(value: object, formatting_type: FormattingType, prefs: FormattingPreferences) -> str:
    """Display text for one value. ``None`` is shown as "no value", never as zero."""
    if value is None:
        return "no value"
    if formatting_type == FormattingType.DATE:
        return format_date(value, prefs)
    if formatting_type == FormattingType.DATETIME:
        return format_datetime(value, prefs)
    if formatting_type == FormattingType.TEXT:
        return str(value)
    number = to_decimal(value)
    if number is None:
        return str(value)
    if formatting_type == FormattingType.PERCENTAGE:
        return format_number(number, prefs, places=1) + "%"
    if formatting_type in (FormattingType.INTEGER, FormattingType.COUNT):
        return format_number(number, prefs, places=0 if number == number.to_integral_value() else _places_for(number))
    if formatting_type == FormattingType.CURRENCY:
        code = prefs.currency
        places = 0 if code in _ZERO_DECIMAL_CURRENCIES else 2
        text = format_number(number, prefs, places=places)
        if not code:
            return text
        return f"{text} {code}" if prefs.conventions.currency_after else f"{code} {text}"
    # decimal
    return format_number(number, prefs, places=min(_places_for(number), 4))


def format_large(value: Decimal, prefs: FormattingPreferences) -> str:
    """Compact text for very large numbers ("12.3 million"); smaller numbers are formatted in full."""
    magnitude = abs(value)
    for size, word in ((Decimal(10) ** 12, "trillion"), (Decimal(10) ** 9, "billion"), (Decimal(10) ** 6, "million")):
        if magnitude >= size:
            return f"{format_number(value / size, prefs, places=1)} {word}"
    return format_number(value, prefs, places=_places_for(value))


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def format_date(value: object, prefs: FormattingPreferences) -> str:
    parsed = _as_date(value)
    if parsed is None:
        return str(value)
    conventions = prefs.conventions
    y, m, d = f"{parsed.year:04d}", f"{parsed.month:02d}", f"{parsed.day:02d}"
    order = {"ymd": (y, m, d), "dmy": (d, m, y), "mdy": (m, d, y)}[conventions.date_order]
    return conventions.date_separator.join(order)


def format_datetime(value: object, prefs: FormattingPreferences) -> str:
    """Date-times with a timezone are shown in the company timezone; naive ones are shown as recorded."""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    elif isinstance(value, datetime):
        parsed = value
    else:
        return str(value)
    if parsed.tzinfo is not None:
        try:
            parsed = parsed.astimezone(ZoneInfo(prefs.timezone))
        except (KeyError, ValueError):
            parsed = parsed.astimezone(UTC)
        suffix = f" ({prefs.timezone})"
    else:
        suffix = ""
    return f"{format_date(parsed.date(), prefs)} {parsed:%H:%M}{suffix}"
