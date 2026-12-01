"""Export limits: environment defaults plus the administrator's ``exports.config`` setting (Module 16).

The environment (``EXPORT_*``) provides the defaults. An administrator with
``settings:manage`` can change the adjustable values through
``PUT /api/v1/exports/config``; they are stored as the application setting
``exports.config`` and validated against fixed bounds. An invalid stored value
is ignored with a warning (the defaults apply), never used.

Changes apply to exports created afterwards: an existing file keeps the expiry it
was given when it was generated.
"""

import logging
from dataclasses import dataclass, replace
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.repositories.application_setting_repository import ApplicationSettingRepository

logger = logging.getLogger("app.exports")

EXPORT_CONFIG_SETTING_KEY = "exports.config"
ExportFormat = Literal["csv", "xlsx", "pdf", "png"]
SourceType = Literal["query_result", "answer", "visualization", "report"]
ALL_FORMATS: tuple[ExportFormat, ...] = ("csv", "xlsx", "pdf", "png")

# Which formats each source supports. A chart has no rows of its own, an answer is prose, and a
# report is a document: the format list is fixed by what each content can faithfully become.
SOURCE_FORMATS: dict[str, tuple[ExportFormat, ...]] = {
    "query_result": ("csv", "xlsx", "pdf"),
    "answer": ("pdf",),
    "visualization": ("pdf", "png"),
    "report": ("pdf",),
}


class ExportConfigValues(BaseModel):
    """The administrator-adjustable export settings (all bounded; unknown fields are rejected)."""

    model_config = ConfigDict(extra="forbid")

    enabled_formats: list[ExportFormat] = Field(default_factory=lambda: list(ALL_FORMATS), max_length=4)
    retention_hours: Annotated[int, Field(ge=1, le=720)] = 24
    max_rows: Annotated[int, Field(ge=1, le=1_000_000)] = 100_000
    max_file_bytes: Annotated[int, Field(ge=10_240, le=524_288_000)] = 52_428_800
    max_generation_seconds: Annotated[int, Field(ge=5, le=1800)] = 60
    pdf_max_table_rows: Annotated[int, Field(ge=10, le=20_000)] = 500
    background_threshold_rows: Annotated[int, Field(ge=0, le=1_000_000)] = 2000

    @field_validator("enabled_formats")
    @classmethod
    def _distinct(cls, value: list[ExportFormat]) -> list[ExportFormat]:
        return [f for f in ALL_FORMATS if f in set(value)]


@dataclass(frozen=True, slots=True)
class ExportLimits:
    enabled_formats: tuple[str, ...] = ALL_FORMATS
    retention_hours: int = 24
    max_rows: int = 100_000
    max_file_bytes: int = 52_428_800
    max_generation_seconds: int = 60
    pdf_max_table_rows: int = 500
    background_threshold_rows: int = 2000
    # Environment only (not adjustable at run time).
    max_active_per_user: int = 3
    rate_limit_per_user: int = 20

    @classmethod
    def from_settings(cls, settings: Settings) -> "ExportLimits":
        return cls(
            retention_hours=settings.export_retention_hours,
            max_rows=settings.export_max_rows,
            max_file_bytes=settings.export_max_file_bytes,
            max_generation_seconds=settings.export_max_generation_seconds,
            pdf_max_table_rows=settings.export_pdf_max_table_rows,
            background_threshold_rows=settings.export_background_threshold_rows,
            max_active_per_user=settings.export_max_active_per_user,
            rate_limit_per_user=settings.export_rate_limit_per_user,
        )

    def with_values(self, values: ExportConfigValues) -> "ExportLimits":
        return replace(self, enabled_formats=tuple(values.enabled_formats), retention_hours=values.retention_hours,
                       max_rows=values.max_rows, max_file_bytes=values.max_file_bytes,
                       max_generation_seconds=values.max_generation_seconds,
                       pdf_max_table_rows=values.pdf_max_table_rows,
                       background_threshold_rows=values.background_threshold_rows)

    def values(self) -> ExportConfigValues:
        return ExportConfigValues(
            enabled_formats=list(self.enabled_formats),  # type: ignore[arg-type]
            retention_hours=self.retention_hours, max_rows=self.max_rows, max_file_bytes=self.max_file_bytes,
            max_generation_seconds=self.max_generation_seconds, pdf_max_table_rows=self.pdf_max_table_rows,
            background_threshold_rows=self.background_threshold_rows,
        )

    def formats_for(self, source_type: str) -> list[str]:
        return [f for f in SOURCE_FORMATS.get(source_type, ()) if f in self.enabled_formats]


class ExportConfigStore:
    """Reads and writes ``exports.config``. Reads never fail: an invalid value falls back to the defaults."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._repository = ApplicationSettingRepository(session)
        self._defaults = ExportLimits.from_settings(settings)

    @property
    def defaults(self) -> ExportLimits:
        return self._defaults

    async def stored(self) -> ExportConfigValues | None:
        setting = await self._repository.get_by_key(EXPORT_CONFIG_SETTING_KEY)
        if setting is None:
            return None
        try:
            # Missing keys take the environment defaults, not the model's.
            return ExportConfigValues.model_validate({**self._defaults.values().model_dump(), **_as_dict(setting.value)})
        except (ValidationError, TypeError):
            logger.warning("Ignoring an invalid export configuration setting",
                           extra={"event": "exports.invalid_config", "setting_key": EXPORT_CONFIG_SETTING_KEY})
            return None

    async def current(self) -> ExportLimits:
        stored = await self.stored()
        return self._defaults.with_values(stored) if stored is not None else self._defaults

    async def save(self, values: ExportConfigValues) -> None:
        body = values.model_dump(mode="json")
        setting = await self._repository.get_by_key(EXPORT_CONFIG_SETTING_KEY)
        if setting is None:
            await self._repository.create(key=EXPORT_CONFIG_SETTING_KEY, value=body,
                                          description="Data export limits and retention (Module 16).")
        else:
            await self._repository.update(setting, {"value": body})


def _as_dict(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("not an object")
    return value
