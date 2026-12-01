"""Effective settings: the environment plus the administrator's stored overrides (Module 17).

``app.core.config.Settings`` (the environment) stays the one configuration
system. Module 17 adds administrator overrides stored in the application
database; ``build_effective_settings`` applies them on a copy of the
environment settings, and every route receives that copy through
``SettingsDep`` (``app.api.deps.get_effective_settings``). Earlier modules read
their limits from ``Settings`` as before, so an override takes effect without
any change to them.

Every stored value is validated again here against the *current* environment
(``FieldSpec.problem``): a value that is out of bounds, for example above a
lowered environment ceiling, is ignored with a warning and the environment value
applies. Invalid storage therefore never loosens a limit.

The result is cached per process for a few seconds (``InstallationOverrides``)
and invalidated immediately when this process saves a change, so a request
never pays more than one small read for it.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.settings.fields import SECTION_SPECS, section_setting_key
from app.admin.settings.secrets import AI_API_KEY_SECRETS, InstallationSecretStore
from app.connectors.security.credentials import CredentialCipher
from app.core.config import Settings
from app.database.session import Database
from app.models.application_setting import ApplicationSetting

logger = logging.getLogger("app.admin")

DEFAULT_CACHE_SECONDS = 5.0


@dataclass(frozen=True, slots=True)
class StoredOverrides:
    """Validated section values as stored (field key -> value) and the decrypted AI keys."""

    sections: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Field keys whose stored value was ignored, per section.
    ignored: dict[str, list[str]] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)

    def value(self, section: str, key: str, default: Any = None) -> Any:
        return self.sections.get(section, {}).get(key, default)

    def has(self, section: str, key: str) -> bool:
        return key in self.sections.get(section, {})


def validate_section(section: str, raw: Any, base: Settings) -> tuple[dict[str, Any], list[str]]:
    """Keep the stored members that are known and valid now; report the rest."""
    spec = SECTION_SPECS[section]
    if not isinstance(raw, dict):
        return {}, ["*"]
    values: dict[str, Any] = {}
    ignored: list[str] = []
    for key, value in raw.items():
        field_spec = spec.get(str(key))
        if field_spec is None or field_spec.storage != "section":
            ignored.append(str(key))
            continue
        value = field_spec.normalize(value)
        if field_spec.problem(value, base) is not None:
            ignored.append(str(key))
            continue
        values[str(key)] = value
    return values, ignored


async def load_overrides(session: AsyncSession, cipher: CredentialCipher | None, base: Settings) -> StoredOverrides:
    keys = [section_setting_key(name) for name in SECTION_SPECS]
    rows = (await session.execute(select(ApplicationSetting).where(ApplicationSetting.key.in_(keys)))).scalars().all()
    sections: dict[str, dict[str, Any]] = {}
    ignored: dict[str, list[str]] = {}
    for row in rows:
        section = row.key.removeprefix("installation.")
        values, bad = validate_section(section, row.value, base)
        sections[section] = values
        if bad:
            ignored[section] = bad
            logger.warning("Ignoring invalid installation settings",
                           extra={"event": "admin.settings.invalid_stored", "setting_key": row.key,
                                  "fields": ", ".join(bad)})
    secrets = await InstallationSecretStore(session, cipher).read_all(list(AI_API_KEY_SECRETS.values()))
    return StoredOverrides(sections=sections, ignored=ignored, secrets=secrets)


def build_effective_settings(base: Settings, stored: StoredOverrides) -> Settings:
    """``base`` with the stored overrides applied. Never modifies ``base``."""
    update: dict[str, Any] = {}
    for section, values in stored.sections.items():
        spec = SECTION_SPECS[section]
        for key, value in values.items():
            field_spec = spec.get(key)
            if field_spec is None or field_spec.settings_attr is None or field_spec.storage != "section":
                continue
            update[field_spec.settings_attr] = value
    for provider, secret_key in AI_API_KEY_SECRETS.items():
        if secret_key in stored.secrets:
            update[f"{provider}_api_key"] = SecretStr(stored.secrets[secret_key])
    # The environment's OpenAI-compatible key is only ever sent to the environment's URL. With an
    # administrator URL that differs, only an administrator-entered key may be used.
    url = update.get("openai_compatible_base_url")
    if (url is not None and url != base.openai_compatible_base_url
            and AI_API_KEY_SECRETS["openai_compatible"] not in stored.secrets):
        update["openai_compatible_api_key"] = None
    if not update:
        return base
    return base.model_copy(update=update)


class InstallationOverrides:
    """Per-process cache of the effective settings, refreshed every few seconds or on ``invalidate``."""

    def __init__(self, cache_seconds: float = DEFAULT_CACHE_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._lock = asyncio.Lock()
        self._base_id: int | None = None
        self._expires = 0.0
        self._stored = StoredOverrides()
        self._effective: Settings | None = None
        self._generation = 0

    def invalidate(self) -> None:
        self._generation += 1
        self._expires = 0.0

    async def snapshot(
        self, base: Settings, database: Database | None, cipher: CredentialCipher | None
    ) -> tuple[Settings, StoredOverrides]:
        if database is None:
            return base, StoredOverrides()
        if self._fresh(base):
            return self._effective, self._stored  # type: ignore[return-value]
        async with self._lock:
            if self._fresh(base):
                return self._effective, self._stored  # type: ignore[return-value]
            generation = self._generation
            try:
                async with database.session() as session:
                    stored = await load_overrides(session, cipher, base)
            except (SQLAlchemyError, OSError) as exc:
                # Keep the last known values (or the environment when there are none) and retry soon.
                logger.warning("Installation settings could not be loaded",
                               extra={"event": "admin.settings.load_failed", "error_type": type(exc).__name__})
                if self._effective is not None and self._base_id == id(base):
                    self._expires = self._clock() + 1.0
                    return self._effective, self._stored
                return base, StoredOverrides()
            effective = build_effective_settings(base, stored)
            if generation == self._generation:
                self._base_id, self._stored, self._effective = id(base), stored, effective
                self._expires = self._clock() + self._cache_seconds
            return effective, stored

    async def effective(self, base: Settings, database: Database | None, cipher: CredentialCipher | None) -> Settings:
        return (await self.snapshot(base, database, cipher))[0]

    def _fresh(self, base: Settings) -> bool:
        return self._effective is not None and self._base_id == id(base) and self._clock() < self._expires
