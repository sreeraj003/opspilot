"""Administration audit events and encrypted installation secrets (Module 17).

``AdminAuditEvent`` is the append-only audit log of administrative actions that
earlier modules did not already record: installation setting changes, secret
changes, configuration tests, audit retention runs and security denials
(permission refusals). Every other area keeps its own event table (Modules 03
to 16); the audit explorer reads all of them together.

``InstallationSecret`` holds secrets an administrator enters in the browser (AI
provider API keys). Values are AES-256-GCM ciphertext produced by the Module 07
``CredentialCipher``; no column ever holds a plaintext secret, and none is
returned by any API.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base_model import TimestampMixin, UUIDPrimaryKeyMixin
from app.models.user_session import IP_ADDRESS_MAX_LENGTH

ADMIN_AUDIT_OUTCOMES = ("success", "failure", "denied")
SECRET_KEY_MAX_LENGTH = 128


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class AdminAuditEventType:
    SETTINGS_UPDATED = "settings_updated"
    SETTING_CHANGED = "application_setting_changed"
    SETTING_DELETED = "application_setting_deleted"
    SECRET_SET = "secret_set"
    SECRET_CLEARED = "secret_cleared"
    # Module 18: stored secrets re-encrypted with a new CONNECTOR_ENCRYPTION_KEY (counts only).
    SECRETS_ROTATED = "secrets_rotated"
    CONFIG_TESTED = "configuration_tested"
    RETENTION_APPLIED = "audit_retention_applied"
    PERMISSION_DENIED = "permission_denied"


class AdminAuditEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "admin_audit_events"
    __table_args__ = (
        CheckConstraint(_in("outcome", ADMIN_AUDIT_OUTCOMES), name="outcome_valid"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        Index("ix_admin_audit_events_created_at", "created_at"),
        Index("ix_admin_audit_events_type_created", "event_type", "created_at"),
        Index("ix_admin_audit_events_actor_created", "actor_user_id", "created_at"),
        {"comment": "Append-only administration audit log. Setting names and outcomes only: no secret values."},
    )

    event_type: Mapped[str] = mapped_column(String(48))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # What the action was about, e.g. ("settings", "query_limits") or ("permission", "audit.read").
    resource_type: Mapped[str | None] = mapped_column(String(48))
    resource_id: Mapped[str | None] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[str | None] = mapped_column(String(128))
    ip_address: Mapped[str | None] = mapped_column(String(IP_ADDRESS_MAX_LENGTH))
    # Changed field names with old and new non-secret values, counts, error codes. Never secrets.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=100)

    def __repr__(self) -> str:
        return f"AdminAuditEvent(event_type={self.event_type!r}, outcome={self.outcome!r})"


class InstallationSecret(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "installation_secrets"
    __table_args__ = (
        CheckConstraint(r"key ~ '^[a-z][a-z0-9_.-]*$'", name="key_format"),
        CheckConstraint("left(ciphertext, 3) = 'v1:'", name="ciphertext_encrypted"),
        {"comment": "Administrator-entered secrets. AES-256-GCM ciphertext only; never returned by the API."},
    )

    key: Mapped[str] = mapped_column(String(SECRET_KEY_MAX_LENGTH), unique=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    def __repr__(self) -> str:  # never the ciphertext
        return f"InstallationSecret(key={self.key!r})"
