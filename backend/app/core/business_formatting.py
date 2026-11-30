"""Company display conventions: currency and locale (Module 13).

Like the business timezone (``app.core.timezones``), each is taken from, in order:

1. the application setting (``business.currency`` / ``business.locale``), changed by
   administrators with ``settings:manage`` through ``PUT /api/v1/settings/{key}``;
2. the environment (``BUSINESS_CURRENCY`` / ``BUSINESS_LOCALE``);
3. the default: no currency (amounts are shown without a currency code) and ``en-US``.

OpsPilot never assumes a currency. An invalid stored setting is ignored (with a warning).
"""

import re

BUSINESS_CURRENCY_SETTING_KEY = "business.currency"
BUSINESS_LOCALE_SETTING_KEY = "business.locale"
DEFAULT_BUSINESS_LOCALE = "en-US"

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_LOCALE_RE = re.compile(r"^[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|\d{3}))?$")


def currency_problem(code: object) -> str | None:
    if not isinstance(code, str) or not _CURRENCY_RE.fullmatch(code):
        return "The currency must be a three-letter ISO 4217 code such as 'USD', 'EUR' or 'INR'."
    return None


def locale_problem(tag: object) -> str | None:
    if not isinstance(tag, str) or not _LOCALE_RE.fullmatch(tag):
        return "The locale must be a BCP 47 language tag such as 'en-US', 'en-IN' or 'de-DE'."
    return None
