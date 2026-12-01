"""Encrypted installation secrets (AI provider API keys entered by an administrator).

Values are encrypted with the Module 07 ``CredentialCipher`` (AES-256-GCM,
``CONNECTOR_ENCRYPTION_KEY``) before they reach the database, bound to the
secret's name as associated data so a ciphertext cannot be moved to another
secret. Without an encryption key nothing can be stored (never plaintext).
Plaintext leaves this module only towards the AI provider configuration; no API
response, log line or audit record contains it.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.security.credentials import CredentialCipher, CredentialDecryptionError, require_cipher
from app.models.admin_audit import InstallationSecret

_NAMESPACE = uuid.UUID("5f0b3c8e-6a1d-4c39-9a57-0e6f2d1b7c41")
_PURPOSE = "installation_secret"

# Provider name -> secret name.
AI_API_KEY_SECRETS: dict[str, str] = {
    "nvidia": "ai.nvidia.api_key",
    "openai_compatible": "ai.openai_compatible.api_key",
}
API_KEY_MIN_LENGTH = 8
API_KEY_MAX_LENGTH = 512


def api_key_problem(value: str) -> str | None:
    """Why ``value`` cannot be an API key. The message never contains the value."""
    if not (API_KEY_MIN_LENGTH <= len(value) <= API_KEY_MAX_LENGTH):
        return f"The API key must be {API_KEY_MIN_LENGTH} to {API_KEY_MAX_LENGTH} characters."
    if any(ch.isspace() for ch in value) or not value.isprintable():
        return "The API key must be a single line without spaces."
    return None


def _aad_id(key: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, key)


@dataclass(frozen=True, slots=True)
class SecretStatus:
    key: str
    configured: bool
    updated_at: datetime | None = None
    # False when a stored value exists but the configured keys cannot decrypt it.
    readable: bool = True


class InstallationSecretStore:
    def __init__(self, session: AsyncSession, cipher: CredentialCipher | None) -> None:
        self._session = session
        self._cipher = cipher

    async def _row(self, key: str) -> InstallationSecret | None:
        return (await self._session.execute(select(InstallationSecret).where(InstallationSecret.key == key))).scalar_one_or_none()

    async def status(self, key: str) -> SecretStatus:
        row = await self._row(key)
        if row is None:
            return SecretStatus(key, configured=False)
        readable = True
        if self._cipher is None:
            readable = False
        else:
            try:
                self._cipher.decrypt(row.ciphertext, connector_id=_aad_id(key), purpose=_PURPOSE)
            except CredentialDecryptionError:
                readable = False
        return SecretStatus(key, configured=True, updated_at=row.updated_at, readable=readable)

    async def read_all(self, keys: list[str]) -> dict[str, str]:
        """Decrypted values of the readable secrets among ``keys``. Unreadable ones are left out."""
        if self._cipher is None or not keys:
            return {}
        rows = (await self._session.execute(select(InstallationSecret).where(InstallationSecret.key.in_(keys)))).scalars()
        values: dict[str, str] = {}
        for row in rows:
            try:
                values[row.key] = self._cipher.decrypt(row.ciphertext, connector_id=_aad_id(row.key), purpose=_PURPOSE)
            except CredentialDecryptionError:
                continue
        return values

    async def set(self, key: str, plaintext: str, *, actor_id: uuid.UUID | None) -> bool:
        """Store (or replace) a secret. Returns True when it replaced an existing value. Caller commits."""
        cipher = require_cipher(self._cipher)
        ciphertext = cipher.encrypt(plaintext, connector_id=_aad_id(key), purpose=_PURPOSE)
        row = await self._row(key)
        if row is None:
            self._session.add(InstallationSecret(key=key, ciphertext=ciphertext, updated_by=actor_id))
            await self._session.flush()
            return False
        row.ciphertext = ciphertext
        row.updated_by = actor_id
        await self._session.flush()
        return True

    async def rotate(self) -> int:
        """Re-encrypt every secret not yet under the primary key (Module 18 key rotation). Caller commits.

        Raises ``CredentialDecryptionError`` when a value cannot be read with the configured keys: the
        old key must still be listed in CONNECTOR_ENCRYPTION_PREVIOUS_KEYS, and nothing is changed.
        """
        cipher = require_cipher(self._cipher)
        changed = 0
        for row in (await self._session.execute(select(InstallationSecret).order_by(InstallationSecret.key))).scalars():
            if not cipher.needs_rotation(row.ciphertext):
                continue
            plaintext = cipher.decrypt(row.ciphertext, connector_id=_aad_id(row.key), purpose=_PURPOSE)
            row.ciphertext = cipher.encrypt(plaintext, connector_id=_aad_id(row.key), purpose=_PURPOSE)
            changed += 1
        await self._session.flush()
        return changed

    async def clear(self, key: str) -> bool:
        row = await self._row(key)
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.flush()
        return True
