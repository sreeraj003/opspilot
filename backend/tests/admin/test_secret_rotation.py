"""Module 18: key rotation also re-encrypts the AI provider keys stored under Administration > Settings.

Runs in a private, freshly migrated database (audit rows cannot be deleted afterwards).
"""

import asyncio
import base64
import sys

import pytest
from alembic import command
from sqlalchemy import text

from app.admin.settings.secrets import AI_API_KEY_SECRETS, InstallationSecretStore
from app.cli.__main__ import rotate_installation_secrets
from app.connectors.security.credentials import CredentialCipher, CredentialDecryptionError
from app.database.session import Database
from tests.conftest import alembic_config, make_settings
from tests.database.test_migrations import empty_database  # noqa: F401  (fixture)

pytestmark = pytest.mark.postgres

OLD_KEY = base64.urlsafe_b64encode(b"a" * 32).decode()
NEW_KEY = base64.urlsafe_b64encode(b"b" * 32).decode()
UNKNOWN_KEY = base64.urlsafe_b64encode(b"c" * 32).decode()
SECRET = "nvapi-rotation-secret-value"


def _cipher(primary: str, previous: str | None = None) -> CredentialCipher:
    cipher = CredentialCipher.from_settings(
        make_settings(connector_encryption_key=primary, connector_encryption_previous_keys=previous)
    )
    assert cipher is not None
    return cipher


def _run(coroutine):  # type: ignore[no-untyped-def]
    if sys.platform == "win32":
        return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(coroutine)


def test_rotation_reencrypts_stored_ai_keys_and_audits_the_count(empty_database: str) -> None:  # noqa: F811
    command.upgrade(alembic_config(empty_database), "head")
    key = AI_API_KEY_SECRETS["nvidia"]

    async def scenario() -> None:
        database = Database.from_settings(make_settings(database_url=empty_database))
        try:
            async with database.session() as session:
                await InstallationSecretStore(session, _cipher(OLD_KEY)).set(key, SECRET, actor_id=None)
                await session.commit()
                before = await session.scalar(text("SELECT ciphertext FROM installation_secrets"))

            async with database.session() as session:
                assert await rotate_installation_secrets(session, _cipher(NEW_KEY, OLD_KEY)) == 1
            async with database.session() as session:
                after = await session.scalar(text("SELECT ciphertext FROM installation_secrets"))
                assert after != before and SECRET not in str(after)
                # The new key alone reads it; the old key alone no longer does.
                assert await InstallationSecretStore(session, _cipher(NEW_KEY)).read_all([key]) == {key: SECRET}
                assert await InstallationSecretStore(session, _cipher(OLD_KEY)).read_all([key]) == {}
                audit = (await session.execute(text(
                    "SELECT details FROM admin_audit_events WHERE event_type = 'secrets_rotated'"))).scalars().all()
                assert audit == [{"values_reencrypted": 1, "source": "cli"}]
                assert await rotate_installation_secrets(session, _cipher(NEW_KEY)) == 0

            # A value no configured key can read stops the rotation without changing anything.
            async with database.session() as session:
                with pytest.raises(CredentialDecryptionError):
                    await rotate_installation_secrets(session, _cipher(UNKNOWN_KEY))
            async with database.session() as session:
                assert await session.scalar(text("SELECT ciphertext FROM installation_secrets")) == after
        finally:
            await database.dispose()

    _run(scenario())
