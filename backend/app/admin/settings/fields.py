"""The administrator-adjustable installation settings (Module 17).

Every adjustable value is described here once, as a ``FieldSpec``. The same
description drives validation, storage, the effective ``Settings`` overrides
and the API (so the frontend renders forms from it instead of repeating rules).

Security rule: limits can only be tightened
-------------------------------------------
For a field with ``env_ceiling=True`` the environment value (``.env``) is the
upper bound: an administrator may lower a row limit, a timeout or a rate limit,
never raise it above what the operator configured. A boolean with
``disable_only=True`` may be switched off but not on when the environment has it
off. Fixed bounds (``minimum`` / ``maximum``) always apply as well, so a stored
value can never bypass the security limits of Modules 03 to 16.

Storage
-------
* ``section``: a member of the section's JSON application setting
  (``installation.<section>``), the default.
* ``setting``: its own application setting (``business.timezone`` and the other
  company conventions Modules 09 and 13 already read).
* ``exports``: the Module 16 ``exports.config`` setting, through ``ExportConfigStore``.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from app.core.business_formatting import (
    BUSINESS_CURRENCY_SETTING_KEY,
    BUSINESS_LOCALE_SETTING_KEY,
    currency_problem,
    locale_problem,
)
from app.core.config import Settings
from app.core.timezones import BUSINESS_TIMEZONE_SETTING_KEY, timezone_problem

FieldKind = Literal["integer", "number", "boolean", "string", "choice"]
Storage = Literal["section", "setting", "exports"]
SectionName = Literal["general", "ai", "query_limits", "retention", "security"]
SECTIONS: tuple[SectionName, ...] = ("general", "ai", "query_limits", "retention", "security")
SECTION_SETTING_PREFIX = "installation."

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def section_setting_key(section: str) -> str:
    return f"{SECTION_SETTING_PREFIX}{section}"


@dataclass(frozen=True, slots=True)
class FieldSpec:
    key: str
    label: str
    description: str
    kind: FieldKind
    # The ``Settings`` attribute this field overrides (None: the value is only stored and read by Module 17).
    settings_attr: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    # The environment value is the upper bound (limits can only be tightened).
    env_ceiling: bool = False
    # A boolean that may only be switched off when the environment has it off.
    disable_only: bool = False
    # None means "no value" (for example: keep audit records forever).
    nullable: bool = False
    choices: tuple[str, ...] = ()
    unit: str | None = None
    storage: Storage = "section"
    storage_key: str | None = None
    # Fixed default for stored-only fields (env-backed fields default to the environment value).
    default: Any = None
    max_length: int = 200

    def environment_value(self, base: Settings) -> Any:
        """The value without any administrator override."""
        if self.settings_attr is not None:
            return getattr(base, self.settings_attr)
        return self.default

    def bounds(self, base: Settings) -> tuple[float | None, float | None]:
        maximum = self.maximum
        if self.env_ceiling and self.settings_attr is not None:
            ceiling = getattr(base, self.settings_attr)
            maximum = ceiling if maximum is None else min(maximum, ceiling)
        return self.minimum, maximum

    def problem(self, value: Any, base: Settings) -> str | None:
        """Why ``value`` is not acceptable for this field, or None. Never echoes secret input (none is accepted here)."""
        if value is None:
            return None if self.nullable else f"{self.label} needs a value."
        if self.kind == "boolean":
            if not isinstance(value, bool):
                return f"{self.label} must be true or false."
            if self.disable_only and value and not self.environment_value(base):
                return f"{self.label} is turned off in the server environment and cannot be turned on here."
            return None
        if self.kind in ("integer", "number"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return f"{self.label} must be a number."
            if self.kind == "integer" and (isinstance(value, float) and not value.is_integer()):
                return f"{self.label} must be a whole number."
            minimum, maximum = self.bounds(base)
            if minimum is not None and value < minimum:
                return f"{self.label} must be at least {_fmt(minimum)}."
            if maximum is not None and value > maximum:
                if self.env_ceiling:
                    return (f"{self.label} must be at most {_fmt(maximum)}: the server environment sets this limit, "
                            "and settings can only tighten it.")
                return f"{self.label} must be at most {_fmt(maximum)}."
            return None
        if self.kind == "choice":
            return None if value in self.choices else f"{self.label} must be one of: {', '.join(self.choices)}."
        if not isinstance(value, str):
            return f"{self.label} must be text."
        if len(value) > self.max_length or _CONTROL_RE.search(value):
            return f"{self.label} must be at most {self.max_length} characters on one line."
        return _string_problem(self, value, base)

    def normalize(self, value: Any) -> Any:
        if value is None:
            return None
        if self.kind == "integer" and isinstance(value, float) and value.is_integer():
            return int(value)
        if self.kind == "number" and isinstance(value, int) and not isinstance(value, bool):
            return float(value)
        if isinstance(value, str):
            value = value.strip()
            if self.key == "currency":
                return value.upper()
            if self.key == "openai_compatible_base_url":
                return value.rstrip("/")
        return value


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _string_problem(spec: FieldSpec, value: str, base: Settings) -> str | None:
    if spec.key == "installation_name":
        return None if value.strip() else "The installation name must not be empty."
    if spec.key == "timezone":
        return timezone_problem(value)
    if spec.key == "locale":
        return locale_problem(value)
    if spec.key == "currency":
        return None if value == "" else currency_problem(value.upper())
    if spec.key in ("nvidia_model", "openai_compatible_model"):
        return None if _MODEL_RE.fullmatch(value) else "Model names may contain letters, digits and . _ : / - only."
    if spec.key == "openai_compatible_base_url":
        return base_url_problem(value, base)
    return None


def base_url_problem(value: str, base: Settings) -> str | None:
    parts = urlsplit(value.strip())
    if not parts.hostname or "@" in parts.netloc or parts.query or parts.fragment:
        return "The base URL must be an absolute URL without credentials, query string or fragment."
    if parts.scheme == "https":
        return None
    # The environment accepts http:// for a local model server outside production; so do settings.
    if parts.scheme == "http" and not base.is_production:
        return None
    return "The base URL must use https://."


@dataclass(frozen=True, slots=True)
class SectionSpec:
    name: SectionName
    title: str
    description: str
    fields: tuple[FieldSpec, ...] = field(default_factory=tuple)

    def get(self, key: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.key == key), None)


def _limit(key: str, attr: str, label: str, description: str, minimum: int, unit: str | None = None) -> FieldSpec:
    return FieldSpec(key=key, label=label, description=description, kind="integer", settings_attr=attr,
                     minimum=minimum, env_ceiling=True, unit=unit)


GENERAL = SectionSpec(
    "general",
    "General",
    "Installation name and the company conventions used for dates, numbers and amounts.",
    (
        FieldSpec("installation_name", "Installation name", "Shown in the application footer and in health responses.",
                  "string", settings_attr="app_name", max_length=100),
        FieldSpec("timezone", "Default timezone", "IANA name used for relative dates such as 'last month'.",
                  "string", settings_attr="business_timezone", storage="setting",
                  storage_key=BUSINESS_TIMEZONE_SETTING_KEY, max_length=64),
        FieldSpec("locale", "Locale", "BCP 47 tag used to format numbers and dates, for example en-US or en-IN.",
                  "string", settings_attr="business_locale", storage="setting",
                  storage_key=BUSINESS_LOCALE_SETTING_KEY, max_length=35),
        FieldSpec("currency", "Currency", "ISO 4217 code for monetary values. Leave empty to show amounts without one.",
                  "string", settings_attr="business_currency", storage="setting",
                  storage_key=BUSINESS_CURRENCY_SETTING_KEY, max_length=3),
    ),
)

AI = SectionSpec(
    "ai",
    "AI provider",
    "Which provider and model OpsPilot uses, and the request limits. API keys are stored encrypted and never shown.",
    (
        FieldSpec("active_provider", "Active provider", "The provider every AI feature uses.", "choice",
                  settings_attr="ai_provider", choices=("nvidia", "openai_compatible")),
        FieldSpec("nvidia_model", "NVIDIA model", "Model name for the NVIDIA provider.", "string",
                  settings_attr="nvidia_model", nullable=True),
        FieldSpec("openai_compatible_model", "OpenAI-compatible model", "Model name for the OpenAI-compatible provider.",
                  "string", settings_attr="openai_compatible_model", nullable=True),
        FieldSpec("openai_compatible_base_url", "OpenAI-compatible base URL",
                  "HTTPS endpoint of the OpenAI-compatible API. A URL other than the environment's needs its own API "
                  "key: the environment key is only ever sent to the environment URL.",
                  "string", settings_attr="openai_compatible_base_url", nullable=True, max_length=2048),
        FieldSpec("temperature", "Temperature", "Sampling temperature for AI requests (0 to 2).", "number",
                  settings_attr="ai_temperature", minimum=0.0, maximum=2.0),
        FieldSpec("max_output_tokens", "Most output tokens", "Upper bound on the tokens one AI reply may use.", "integer",
                  settings_attr="ai_max_output_tokens", minimum=1, env_ceiling=True, unit="tokens"),
        FieldSpec("request_timeout_seconds", "Request timeout", "How long one AI request may take.", "number",
                  settings_attr="ai_request_timeout_seconds", minimum=1.0, env_ceiling=True, unit="seconds"),
        FieldSpec("max_retries", "Retries", "Retries after a temporary provider failure.", "integer",
                  settings_attr="ai_max_retries", minimum=0, env_ceiling=True),
        FieldSpec("infer_meanings", "Understand everyday business wording",
                  "On: the assistant works out words such as profit, best sellers or clients from your data when no "
                  "business term defines them, and tells the user how it calculated them. Off (strict mode): only "
                  "defined business terms are used, and anything else is asked back to the user.",
                  "boolean", settings_attr="ai_understand_infer_meanings"),
    ),
)

QUERY_LIMITS = SectionSpec(
    "query_limits",
    "Query and execution limits",
    "Limits on generated SQL, the security guard and query execution. Each can be lowered below the server "
    "environment's value, never raised above it.",
    (
        _limit("sql_max_row_limit", "ai_sql_max_row_limit", "Generated SQL row limit",
               "LIMIT added to generated SQL.", 1, "rows"),
        _limit("guard_max_result_rows", "ai_sql_guard_max_result_rows", "Guard result row limit",
               "Most rows the security guard lets a query return.", 1, "rows"),
        _limit("guard_max_execution_seconds", "ai_sql_guard_max_execution_seconds", "Guard time limit",
               "Execution time the guard grants an approved query.", 1, "seconds"),
        _limit("guard_max_sql_length", "ai_sql_guard_max_sql_length", "Longest SQL", "Longest SQL the guard accepts.",
               100, "characters"),
        _limit("guard_max_joins", "ai_sql_guard_max_joins", "Most joins", "Joins allowed in one query.", 0),
        _limit("guard_max_tables", "ai_sql_guard_max_tables", "Most tables", "Tables allowed in one query.", 1),
        _limit("approval_ttl_seconds", "ai_sql_approval_ttl_seconds", "Approval lifetime",
               "How long an execution approval stays valid.", 10, "seconds"),
        _limit("exec_max_rows", "ai_sql_exec_max_rows", "Execution row limit",
               "Most rows accepted from the company API.", 1, "rows"),
        _limit("exec_max_duration_seconds", "ai_sql_exec_max_duration_seconds", "Execution time limit",
               "How long one execution may take.", 1, "seconds"),
        _limit("exec_max_response_bytes", "ai_sql_exec_max_response_bytes", "Largest API response",
               "Largest company API response accepted.", 1024, "bytes"),
        _limit("exec_max_result_bytes", "ai_sql_exec_max_result_bytes", "Largest stored result",
               "Largest normalized result kept for delivery.", 1024, "bytes"),
        _limit("exec_max_concurrent_per_user", "ai_sql_exec_max_concurrent_per_user", "Concurrent executions per person",
               "Executions one person may run at the same time.", 1),
        _limit("exec_rate_limit_per_user", "ai_sql_exec_rate_limit_per_user", "Executions per person per minute",
               "Execution requests one person may make per minute.", 1),
        _limit("sql_rate_limit_per_user", "ai_sql_rate_limit_per_user", "SQL generations per person per minute",
               "SQL generation requests one person may make per minute.", 1),
        _limit("understand_rate_limit_per_user", "ai_understand_rate_limit_per_user",
               "Questions per person per minute", "Question interpretations one person may request per minute.", 1),
        _limit("answer_rate_limit_per_user", "ai_answer_rate_limit_per_user", "Answers per person per minute",
               "Answer generations one person may request per minute.", 1),
    ),
)

RETENTION = SectionSpec(
    "retention",
    "Retention",
    "How long records are kept. Removal runs in bounded batches and is itself audited.",
    (
        FieldSpec("audit_retention_days", "Audit log retention",
                  "Audit records older than this are removed. Empty keeps them forever.", "integer",
                  minimum=90, maximum=3650, nullable=True, unit="days"),
        FieldSpec("usage_retention_days", "AI usage record retention",
                  "AI usage records older than this are removed. Empty keeps them forever.", "integer",
                  minimum=30, maximum=3650, nullable=True, unit="days"),
        FieldSpec("result_retention_minutes", "Query result retention",
                  "How long delivered query results stay available for viewing, answers, charts and exports.",
                  "integer", settings_attr="ai_sql_exec_result_retention_minutes", minimum=1, env_ceiling=True,
                  unit="minutes"),
        FieldSpec("conversation_retention_days", "Conversation retention",
                  "Conversations with no activity for this long are removed with their messages. Empty keeps them "
                  "until their owner deletes them (deleted conversations are always removed at the next sweep).",
                  "integer", minimum=1, maximum=3650, nullable=True, unit="days"),
        FieldSpec("export_retention_hours", "Export file retention",
                  "Export files are deleted after this. Shared with the export settings.", "integer",
                  settings_attr="export_retention_hours", minimum=1, maximum=720, unit="hours", storage="exports"),
    ),
)

SECURITY = SectionSpec(
    "security",
    "Security",
    "Sign-in and session preferences. Each can be made stricter than the server environment, never looser.",
    (
        _limit("login_max_failed_attempts", "login_max_failed_attempts", "Failed sign-ins before lockout",
               "Consecutive failed sign-ins that lock an account for a while.", 1),
        _limit("refresh_token_expire_days", "refresh_token_expire_days", "Idle session lifetime",
               "Days a session stays signed in without use.", 1, "days"),
        _limit("session_absolute_max_days", "session_absolute_max_days", "Longest session",
               "Days after which every session must sign in again.", 1, "days"),
        _limit("password_reset_token_expire_minutes", "password_reset_token_expire_minutes", "Reset link lifetime",
               "Minutes a password reset link stays valid.", 5, "minutes"),
        FieldSpec("password_reset_admin_links_enabled", "Administrator reset links",
                  "Let administrators create password reset links for users.", "boolean",
                  settings_attr="password_reset_admin_links_enabled", disable_only=True),
        FieldSpec("record_permission_denials", "Record permission denials",
                  "Add an audit record when someone is refused an administrative action (at most one per person, "
                  "permission and minute).", "boolean", default=True),
    ),
)

SECTION_SPECS: dict[str, SectionSpec] = {s.name: s for s in (GENERAL, AI, QUERY_LIMITS, RETENTION, SECURITY)}
