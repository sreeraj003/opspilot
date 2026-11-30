"""The company's formatting preferences: currency, locale and timezone (Module 13).

Each comes from the application setting, then the environment, then the
default (see ``app.core.business_formatting`` and ``app.core.timezones``).
Invalid stored settings are ignored with a warning, never applied.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.answers.formatters.values import FormattingPreferences
from app.ai.understanding.services.timezone_service import BusinessTimezoneService
from app.core.business_formatting import (
    BUSINESS_CURRENCY_SETTING_KEY,
    BUSINESS_LOCALE_SETTING_KEY,
    currency_problem,
    locale_problem,
)
from app.core.config import Settings
from app.repositories.application_setting_repository import ApplicationSettingRepository

logger = logging.getLogger("app.ai.answers")


class FormattingPreferencesService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._settings = settings
        self._repository = ApplicationSettingRepository(session)
        self._timezone = BusinessTimezoneService(session, settings)

    async def current(self) -> FormattingPreferences:
        currency = self._settings.business_currency or None
        locale = self._settings.business_locale
        stored = await self._repository.get_by_key(BUSINESS_CURRENCY_SETTING_KEY)
        if stored is not None:
            value = stored.value.strip().upper() if isinstance(stored.value, str) else stored.value
            if value in ("", None):
                currency = None
            elif currency_problem(value) is None:
                currency = str(value)
            else:
                self._invalid(BUSINESS_CURRENCY_SETTING_KEY)
        stored = await self._repository.get_by_key(BUSINESS_LOCALE_SETTING_KEY)
        if stored is not None:
            if locale_problem(stored.value) is None:
                locale = str(stored.value)
            else:
                self._invalid(BUSINESS_LOCALE_SETTING_KEY)
        timezone = await self._timezone.current()
        return FormattingPreferences(locale=locale, currency=currency, timezone=timezone.name)

    @staticmethod
    def _invalid(key: str) -> None:
        logger.warning("Ignoring invalid formatting setting", extra={"event": "ai.answers.invalid_setting",
                                                                      "setting_key": key})
