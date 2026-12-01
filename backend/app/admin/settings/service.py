"""Installation settings: read, validate, update, AI keys and configuration tests (Module 17).

Reads and writes go through the stores earlier modules already use, so nothing
is duplicated: company conventions are the ``business.*`` application settings
(Modules 09 and 13), export retention is the ``exports.config`` setting
(Module 16, through ``ExportConfigStore``), and secrets use the Module 07
``CredentialCipher``. Section values live in ``installation.<section>``.

Every write validates the whole change first (``validate``) and is refused as a
whole when any part is invalid. A saved change is audited with its field names
and old and new values (never a secret) and takes effect at once in this process
(the override cache is invalidated) and within seconds in others.
"""

import uuid
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.audit.recorder import AdminAuditRecorder
from app.admin.settings.fields import SECTION_SPECS, FieldSpec, SectionSpec, section_setting_key
from app.admin.settings.overrides import (
    InstallationOverrides,
    StoredOverrides,
    build_effective_settings,
    load_overrides,
)
from app.admin.settings.schemas import (
    ConnectorConfigurationSummary,
    InstallationProfile,
    InstallationSettingsRead,
    ProviderCredentialStatus,
    ProviderStatus,
    SettingChange,
    SettingFieldRead,
    SettingProblem,
    SettingSectionRead,
    SettingsValidationResult,
    UnavailableSetting,
)
from app.admin.settings.secrets import AI_API_KEY_SECRETS, InstallationSecretStore, api_key_problem
from app.ai.config.provider_config import ProviderConfigService
from app.ai.schemas.admin import ProviderTestResult
from app.ai.services.llm_service import LLMService
from app.ai.services.provider_admin_service import ProviderAdminService
from app.ai.services.usage_service import UsageService
from app.ai.answers.services.formatting_service import FormattingPreferencesService
from app.connectors.security.credentials import CredentialCipher, require_cipher
from app.core.config import Settings
from app.core.exceptions import InvalidInputError, NotFoundError
from app.database.transaction import transaction
from app.exports.config import ExportConfigStore
from app.models.admin_audit import AdminAuditEventType
from app.models.application_setting import ApplicationSetting
from app.models.connector import ExternalAPIConnector
from app.repositories.application_setting_repository import ApplicationSettingRepository

PROVIDER_NAMES = {"nvidia": "NVIDIA", "openai_compatible": "OpenAI-compatible"}


class SectionNotFoundError(NotFoundError):
    message = "There is no settings section with this name."


class SettingsValidationError(InvalidInputError):
    message = "The settings are not valid."


class InstallationSettingsService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        base: Settings,
        overrides: InstallationOverrides,
        cipher: CredentialCipher | None,
        ai_http: httpx.AsyncClient | None = None,
    ) -> None:
        self._session = session
        self._base = base
        self._overrides = overrides
        self._cipher = cipher
        self._ai_http = ai_http
        self._settings = ApplicationSettingRepository(session)
        self._secrets = InstallationSecretStore(session, cipher)
        self._exports = ExportConfigStore(session, base)

    # --- reading -----------------------------------------------------------------------------------------

    async def _stored(self) -> StoredOverrides:
        return await load_overrides(self._session, self._cipher, self._base)

    async def _raw_section(self, section: str) -> ApplicationSetting | None:
        return await self._settings.get_by_key(section_setting_key(section))

    async def _setting_value(self, spec: FieldSpec) -> tuple[bool, Any]:
        """(overridden, value) for a field stored as its own application setting."""
        assert spec.storage_key is not None
        row = await self._settings.get_by_key(spec.storage_key)
        if row is None:
            return False, None
        value = spec.normalize(row.value) if isinstance(row.value, str) else row.value
        if spec.problem(value, self._base) is not None:
            return False, None
        return True, value

    async def _current(self, spec: FieldSpec, stored: StoredOverrides) -> tuple[bool, Any]:
        if spec.storage == "section":
            section = next(name for name, s in SECTION_SPECS.items() if spec in s.fields)
            if stored.has(section, spec.key):
                return True, stored.value(section, spec.key)
            return False, spec.environment_value(self._base)
        if spec.storage == "setting":
            overridden, value = await self._setting_value(spec)
            return (True, value) if overridden else (False, spec.environment_value(self._base))
        stored_exports = await self._exports.stored()
        if stored_exports is not None and stored_exports.retention_hours != self._exports.defaults.retention_hours:
            return True, stored_exports.retention_hours
        return False, self._exports.defaults.retention_hours

    async def _section_read(self, spec: SectionSpec, stored: StoredOverrides) -> SettingSectionRead:
        fields: list[SettingFieldRead] = []
        ignored = set(stored.ignored.get(spec.name, []))
        for field_spec in spec.fields:
            overridden, value = await self._current(field_spec, stored)
            environment_value = field_spec.environment_value(self._base)
            minimum, maximum = field_spec.bounds(self._base)
            source = "override" if overridden else ("environment" if field_spec.settings_attr else "default")
            fields.append(SettingFieldRead(
                key=field_spec.key, label=field_spec.label, description=field_spec.description, kind=field_spec.kind,
                value=_json(value), environment_value=_json(environment_value), overridden=overridden,
                source=source, ignored_override=field_spec.key in ignored or "*" in ignored,
                minimum=minimum, maximum=maximum, env_ceiling=field_spec.env_ceiling,
                disable_only=field_spec.disable_only, nullable=field_spec.nullable or field_spec.key == "currency",
                choices=list(field_spec.choices), unit=field_spec.unit,
            ))
        row = await self._raw_section(spec.name)
        return SettingSectionRead(name=spec.name, title=spec.title, description=spec.description, fields=fields,
                                  notes=_notes(spec.name), updated_at=row.updated_at if row else None)

    async def read_section(self, section: str) -> SettingSectionRead:
        spec = _section(section)
        return await self._section_read(spec, await self._stored())

    async def read_all(self, *, can_manage: bool) -> InstallationSettingsRead:
        stored = await self._stored()
        sections = [await self._section_read(spec, stored) for spec in SECTION_SPECS.values()]
        effective = build_effective_settings(self._base, stored)
        return InstallationSettingsRead(
            sections=sections,
            providers=_providers(effective),
            credentials=await self._credentials(),
            encryption_configured=self._cipher is not None,
            connectors=await self._connector_summary(),
            unavailable=[UnavailableSetting(
                key="conversation_retention_days", label="Conversation retention",
                reason="OpsPilot has no chat conversations yet (Module 14 is not built), so there is nothing to keep "
                       "or remove. Query results, answers and exports follow the retention settings above.")],
            can_manage=can_manage,
        )

    async def _credentials(self) -> list[ProviderCredentialStatus]:
        items = []
        for provider, secret_key in AI_API_KEY_SECRETS.items():
            status = await self._secrets.status(secret_key)
            env_configured = getattr(self._base, f"{provider}_api_key") is not None
            source = "database" if status.configured and status.readable else ("environment" if env_configured else None)
            items.append(ProviderCredentialStatus(
                provider=provider, display_name=PROVIDER_NAMES[provider], source=source,
                database_key_configured=status.configured, database_key_readable=status.readable,
                environment_key_configured=env_configured, updated_at=status.updated_at,
            ))
        return items

    async def _connector_summary(self) -> ConnectorConfigurationSummary:
        c = ExternalAPIConnector
        row = (await self._session.execute(
            select(
                func.count(),
                func.count().filter(c.is_active),
                func.count().filter(c.last_test_status == "passed"),
                func.count().filter(c.last_test_status == "failed"),
            ).where(c.deleted_at.is_(None))
        )).one()
        total, active, passed, failed = (int(v) for v in row)
        b = self._base
        return ConnectorConfigurationSummary(
            total=total, active=active, inactive=total - active, test_passed=passed, test_failed=failed,
            untested=total - passed - failed, encryption_configured=self._cipher is not None,
            allowed_hosts=len(b.connector_allowed_hosts), allowed_private_networks=len(b.connector_allowed_private_networks),
            plain_http_allowed=b.connector_http_allowed, max_timeout_seconds=b.connector_max_timeout_seconds,
            max_response_bytes=b.connector_max_response_bytes_limit,
        )

    async def profile(self) -> InstallationProfile:
        stored = await self._stored()
        name = stored.value("general", "installation_name") or self._base.app_name
        preferences = await FormattingPreferencesService(self._session, self._base).current()
        return InstallationProfile(installation_name=name, timezone=preferences.timezone, locale=preferences.locale,
                                   currency=preferences.currency)

    # --- validation ----------------------------------------------------------------------------------------

    async def validate(self, section: str, values: dict[str, Any]) -> SettingsValidationResult:
        spec = _section(section)
        stored = await self._stored()
        problems: list[SettingProblem] = []
        changes: list[SettingChange] = []
        normalized: dict[str, Any] = {}
        for key, raw in values.items():
            field_spec = spec.get(key)
            if field_spec is None:
                problems.append(SettingProblem(field=key, message="This setting does not exist in this section."))
                continue
            value = field_spec.normalize(raw)
            problem = field_spec.problem(value, self._base) if value is not None else None
            if problem:
                problems.append(SettingProblem(field=key, message=problem))
                continue
            normalized[key] = value
            overridden, old = await self._current(field_spec, stored)
            new = value if value is not None else (
                self._exports.defaults.retention_hours if field_spec.storage == "exports"
                else field_spec.environment_value(self._base))
            if old != new or (value is None) == overridden:
                changes.append(SettingChange(field=key, old=_json(old), new=_json(new)))
        if spec.name == "ai" and not problems:
            problems.extend(await self._ai_problems(normalized, stored))
        return SettingsValidationResult(valid=not problems, problems=problems, changes=changes)

    def _candidate(self, stored: StoredOverrides, section: str, values: dict[str, Any]) -> tuple[Settings, StoredOverrides]:
        merged = dict(stored.sections.get(section, {}))
        for key, value in values.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        candidate = StoredOverrides(sections={**stored.sections, section: merged}, ignored=stored.ignored,
                                    secrets=stored.secrets)
        return build_effective_settings(self._base, candidate), candidate

    async def _ai_problems(self, values: dict[str, Any], stored: StoredOverrides) -> list[SettingProblem]:
        candidate, candidate_stored = self._candidate(stored, "ai", values)
        problems: list[SettingProblem] = []
        url = candidate_stored.value("ai", "openai_compatible_base_url")
        if (url is not None and url != self._base.openai_compatible_base_url
                and AI_API_KEY_SECRETS["openai_compatible"] not in stored.secrets):
            problems.append(SettingProblem(
                field="openai_compatible_base_url",
                message="Save an OpenAI-compatible API key first: the environment's key is only sent to the "
                        "environment's URL, never to a URL entered here."))
        if "active_provider" in values:
            active = ProviderConfigService(candidate).active()
            if not active.configured:
                problems.append(SettingProblem(
                    field="active_provider",
                    message=f"{active.display_name} is not fully configured (missing: "
                            f"{', '.join(_friendly(m) for m in active.missing_settings)})."))
        return problems

    # --- writing ---------------------------------------------------------------------------------------------

    async def update(self, section: str, values: dict[str, Any], *, actor_id: uuid.UUID,
                     ip_address: str | None = None) -> SettingSectionRead:
        spec = _section(section)
        result = await self.validate(section, values)
        if not result.valid:
            raise SettingsValidationError(details=[p.model_dump() for p in result.problems])
        async with transaction(self._session):
            section_values: dict[str, Any] = {}
            for key, raw in values.items():
                field_spec = spec.get(key)
                assert field_spec is not None
                value = field_spec.normalize(raw)
                if field_spec.storage == "section":
                    section_values[key] = value
                elif field_spec.storage == "setting":
                    await self._write_setting(field_spec, value)
                else:
                    await self._write_export_retention(value)
            if section_values:
                await self._write_section(spec, section_values)
            if result.changes:
                await AdminAuditRecorder(self._session).record(
                    AdminAuditEventType.SETTINGS_UPDATED, actor_user_id=actor_id, resource_type="settings",
                    resource_id=spec.name, ip_address=ip_address,
                    details={"section": spec.name, "changes": [c.model_dump() for c in result.changes]},
                )
        self._overrides.invalidate()
        return await self.read_section(section)

    async def _write_section(self, spec: SectionSpec, values: dict[str, Any]) -> None:
        key = section_setting_key(spec.name)
        row = await self._settings.get_by_key(key)
        current = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
        # Members that are no longer valid are dropped on the next save rather than kept forever.
        current = {k: v for k, v in current.items() if spec.get(k) is not None}
        for name, value in values.items():
            if value is None:
                current.pop(name, None)
            else:
                current[name] = value
        if row is None:
            if current:
                await self._settings.create(key=key, value=current, description=f"{spec.title} (Module 17 settings).")
        elif current:
            await self._settings.update(row, {"value": current})
        else:
            await self._settings.delete(row)

    async def _write_setting(self, spec: FieldSpec, value: Any) -> None:
        assert spec.storage_key is not None
        row = await self._settings.get_by_key(spec.storage_key)
        if value is None:
            if row is not None:
                await self._settings.delete(row)
        elif row is None:
            await self._settings.create(key=spec.storage_key, value=value, description=spec.label)
        else:
            await self._settings.update(row, {"value": value})

    async def _write_export_retention(self, value: int | None) -> None:
        current = await self._exports.stored() or self._exports.defaults.values()
        hours = value if value is not None else self._exports.defaults.retention_hours
        await self._exports.save(current.model_copy(update={"retention_hours": hours}))

    # --- AI provider keys and tests ------------------------------------------------------------------------------

    async def set_api_key(self, provider: str, api_key: str, *, actor_id: uuid.UUID, ip_address: str | None = None) -> None:
        secret_key = _secret_key(provider)
        problem = api_key_problem(api_key.strip())
        if problem:
            raise InvalidInputError(problem)
        require_cipher(self._cipher)
        async with transaction(self._session):
            replaced = await self._secrets.set(secret_key, api_key.strip(), actor_id=actor_id)
            await AdminAuditRecorder(self._session).record(
                AdminAuditEventType.SECRET_SET, actor_user_id=actor_id, resource_type="ai_provider",
                resource_id=provider, ip_address=ip_address, details={"provider": provider, "replaced": replaced},
            )
        self._overrides.invalidate()

    async def clear_api_key(self, provider: str, *, actor_id: uuid.UUID, ip_address: str | None = None) -> None:
        secret_key = _secret_key(provider)
        async with transaction(self._session):
            if not await self._secrets.clear(secret_key):
                raise NotFoundError("No API key is stored for this provider.")
            await AdminAuditRecorder(self._session).record(
                AdminAuditEventType.SECRET_CLEARED, actor_user_id=actor_id, resource_type="ai_provider",
                resource_id=provider, ip_address=ip_address, details={"provider": provider},
            )
        self._overrides.invalidate()

    async def test_ai(self, values: dict[str, Any], *, actor_id: uuid.UUID) -> ProviderTestResult:
        """Send the fixed Module 08 test prompt with the saved or the given (unsaved) AI settings."""
        stored = await self._stored()
        if values:
            result = await self.validate("ai", values)
            if not result.valid:
                raise SettingsValidationError(details=[p.model_dump() for p in result.problems])
            normalized = {k: SECTION_SPECS["ai"].get(k).normalize(v) for k, v in values.items()}  # type: ignore[union-attr]
            candidate, _ = self._candidate(stored, "ai", normalized)
        else:
            candidate = build_effective_settings(self._base, stored)
        configs = ProviderConfigService(candidate)
        usage = UsageService(self._session)
        llm = LLMService(configs=configs, http=self._ai_http, usage=usage)
        # Module 08's test: fixed prompt, usage record and audit event (ai_provider_tested).
        return await ProviderAdminService(self._session, configs=configs, llm=llm, usage=usage).test(actor_id)


def _section(name: str) -> SectionSpec:
    spec = SECTION_SPECS.get(name)
    if spec is None:
        raise SectionNotFoundError()
    return spec


def _secret_key(provider: str) -> str:
    key = AI_API_KEY_SECRETS.get(provider)
    if key is None:
        raise NotFoundError("Unknown AI provider.")
    return key


def _providers(effective: Settings) -> list[ProviderStatus]:
    return [
        ProviderStatus(name=c.name, display_name=c.display_name, model=c.model, base_url=c.base_url,
                       is_active=c.is_active, configured=c.configured,
                       missing_settings=[_friendly(m) for m in c.missing_settings])
        for c in ProviderConfigService(effective).all()
    ]


def _friendly(variable: str) -> str:
    return {
        "NVIDIA_API_KEY": "API key", "OPENAI_COMPATIBLE_API_KEY": "API key", "NVIDIA_MODEL": "model",
        "OPENAI_COMPATIBLE_MODEL": "model", "OPENAI_COMPATIBLE_BASE_URL": "base URL",
    }.get(variable, variable)


def _notes(section: str) -> list[str]:
    if section == "query_limits":
        return ["Export limits (rows, file size, formats) are part of the export settings below."]
    if section == "retention":
        return ["Removal of expired audit and usage records runs automatically and can also be started from the "
                "audit log page."]
    if section == "ai":
        return ["API keys entered here are encrypted with the connector encryption key and replace the environment "
                "key for that provider."]
    return []


def _json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "get_secret_value"):  # never a secret
        return None
    return value
