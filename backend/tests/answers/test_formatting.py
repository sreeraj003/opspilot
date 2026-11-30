"""Module 13: deterministic, locale-aware formatting (company currency, locale and timezone)."""

from decimal import Decimal

from app.ai.answers.formatters.values import FormattingPreferences, FormattingType, format_large, format_value

T = FormattingType


def test_currency_uses_the_configured_code_and_never_assumes_one() -> None:
    assert format_value("142000", T.CURRENCY, FormattingPreferences(currency="USD")) == "USD 142,000.00"
    assert format_value("142000", T.CURRENCY, FormattingPreferences(currency=None)) == "142,000.00"
    assert format_value("1234.5", T.CURRENCY, FormattingPreferences(locale="de-DE", currency="EUR")) == "1.234,50 EUR"
    assert format_value("1500", T.CURRENCY, FormattingPreferences(currency="JPY")) == "JPY 1,500"


def test_indian_grouping_follows_the_locale() -> None:
    prefs = FormattingPreferences(locale="en-IN", currency="INR")
    assert format_value("1234567.5", T.CURRENCY, prefs) == "INR 12,34,567.50"
    assert format_value(1234567, T.INTEGER, prefs) == "12,34,567"


def test_percentages_integers_and_decimals() -> None:
    prefs = FormattingPreferences()
    assert format_value(Decimal("13.5593"), T.PERCENTAGE, prefs) == "13.6%"
    assert format_value(-1250, T.INTEGER, prefs) == "-1,250"
    assert format_value("0.12345", T.DECIMAL, prefs) == "0.1235"
    assert format_value(str(2**63), T.COUNT, prefs) == "9,223,372,036,854,775,808"


def test_null_is_shown_as_no_value_not_zero() -> None:
    assert format_value(None, T.CURRENCY, FormattingPreferences(currency="USD")) == "no value"


def test_dates_and_datetimes_follow_locale_and_timezone() -> None:
    assert format_value("2026-11-05", T.DATE, FormattingPreferences(locale="en-US")) == "11/05/2026"
    assert format_value("2026-11-05", T.DATE, FormattingPreferences(locale="en-GB")) == "05/11/2026"
    assert format_value("2026-11-05", T.DATE, FormattingPreferences(locale="de-DE")) == "05.11.2026"
    shown = format_value("2026-11-05T20:00:00Z", T.DATETIME, FormattingPreferences(locale="en-GB", timezone="Asia/Kolkata"))
    assert shown == "06/11/2026 01:30 (Asia/Kolkata)"
    assert format_value("2026-11-05T20:00:00", T.DATETIME, FormattingPreferences()) == "11/05/2026 20:00"


def test_large_numbers_and_formatting_never_change_the_value() -> None:
    value = Decimal("12345678.91")
    assert format_large(value, FormattingPreferences()) == "12.3 million"
    assert value == Decimal("12345678.91")
    assert format_value("12345678.91", T.DECIMAL, FormattingPreferences(locale="fr-FR")) == "12 345 678,91"


def test_unknown_locale_falls_back_to_its_language() -> None:
    assert format_value("1234.5", T.DECIMAL, FormattingPreferences(locale="de-AT")) == "1.234,5"
    assert format_value("1234.5", T.DECIMAL, FormattingPreferences(locale="sw-KE")) == "1,234.5"
