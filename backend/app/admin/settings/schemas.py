"""API contracts of the installation settings (Module 17). None of them can carry a secret value."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from app.admin.settings.secrets import API_KEY_MAX_LENGTH

FieldSource = Literal["override", "environment", "default"]


class SettingFieldRead(BaseModel):
    key: str
    label: str
    description: str
    kind: Literal["integer", "number", "boolean", "string", "choice"]
    value: JsonValue = Field(description="The value in effect.")
    environment_value: JsonValue = Field(description="The value without an administrator override.")
    overridden: bool
    source: FieldSource
    # A stored value exists but is no longer valid (for example above a lowered environment limit): it is ignored.
    ignored_override: bool = False
    minimum: float | None = None
    maximum: float | None = None
    env_ceiling: bool = False
    disable_only: bool = False
    nullable: bool = False
    choices: list[str] = Field(default_factory=list)
    unit: str | None = None


class SettingSectionRead(BaseModel):
    name: str
    title: str
    description: str
    fields: list[SettingFieldRead]
    notes: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None


class SettingsUpdate(BaseModel):
    """Body of ``PUT /admin/settings/{section}`` and its ``/validate``: only the fields to change.

    ``null`` removes the override, so the environment value (or the default) applies again.
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    values: dict[str, JsonValue] = Field(max_length=40)

    @field_validator("values")
    @classmethod
    def _keys(cls, value: dict[str, Any]) -> dict[str, Any]:
        for key in value:
            if not (1 <= len(key) <= 64) or not key.replace("_", "").isalnum():
                raise ValueError("unknown setting name")
        return value


class SettingProblem(BaseModel):
    field: str | None
    message: str


class SettingChange(BaseModel):
    field: str
    old: JsonValue
    new: JsonValue


class SettingsValidationResult(BaseModel):
    valid: bool
    problems: list[SettingProblem]
    changes: list[SettingChange]


class ProviderCredentialStatus(BaseModel):
    provider: str
    display_name: str
    # Where the key in use comes from. The key itself is never returned, not even partly.
    source: Literal["database", "environment"] | None
    database_key_configured: bool
    database_key_readable: bool
    environment_key_configured: bool
    updated_at: datetime | None = None


class ProviderStatus(BaseModel):
    name: str
    display_name: str
    model: str | None
    base_url: str | None
    is_active: bool
    configured: bool
    missing_settings: list[str]


class APIKeyWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    api_key: str = Field(min_length=1, max_length=API_KEY_MAX_LENGTH, repr=False)


class AITestRequest(BaseModel):
    """Optional unsaved AI settings to test. Without them the saved configuration is tested."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    values: dict[str, JsonValue] = Field(default_factory=dict, max_length=20)


class ConnectorConfigurationSummary(BaseModel):
    total: int
    active: int
    inactive: int
    test_passed: int
    test_failed: int
    untested: int
    encryption_configured: bool
    allowed_hosts: int
    allowed_private_networks: int
    plain_http_allowed: bool
    max_timeout_seconds: int
    max_response_bytes: int


class UnavailableSetting(BaseModel):
    key: str
    label: str
    reason: str


class InstallationSettingsRead(BaseModel):
    sections: list[SettingSectionRead]
    providers: list[ProviderStatus]
    credentials: list[ProviderCredentialStatus]
    encryption_configured: bool
    connectors: ConnectorConfigurationSummary
    unavailable: list[UnavailableSetting]
    can_manage: bool


class InstallationProfile(BaseModel):
    installation_name: str
    timezone: str
    locale: str
    currency: str | None
