"""Fixtures for Module 17 tests: the real app on PostgreSQL, real login, real RBAC.

``Admin`` extends the Module 04 ``Rbac`` harness (an installation administrator
plus helpers that go through the HTTP API) with members holding chosen system
permissions, direct record seeding for usage metrics, and a mocked AI provider
(``FakeProvider``) so configuration tests never reach a real provider.
"""

import base64
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.ai.conftest import API_KEY, MODEL, FakeProvider
from tests.auth.conftest import Api, api_factory  # noqa: F401  (fixture)
from tests.rbac.conftest import Rbac

pytestmark = pytest.mark.postgres

ENCRYPTION_KEY = base64.urlsafe_b64encode(b"a" * 32).decode()
ADMIN_SETTING_KEYS = "('installation.general', 'installation.ai', 'installation.query_limits', " \
                     "'installation.retention', 'installation.security', 'business.timezone', 'business.locale', " \
                     "'business.currency', 'exports.config')"


class Admin(Rbac):
    provider: FakeProvider

    def __init__(self, api: Api) -> None:
        super().__init__(api)
        self._roles = 0

    def member(self, *keys: str) -> tuple[uuid.UUID, dict[str, str]]:
        """A new user holding exactly these system permissions (through a custom role)."""
        user_id, headers = self.user("member")
        if keys:
            self._roles += 1
            role_id = self.role_with(f"admin_test_role_{self._roles}", *(self.system_permission_id(k) for k in keys))
            self.assign_role(user_id, role_id)
        return user_id, headers

    def sql(self, statement: str, **params: Any) -> list[Any]:
        return self.api.sql(statement, **params)

    def admin_events(self, event_type: str | None = None) -> list[Any]:
        if event_type is None:
            return self.sql("SELECT * FROM admin_audit_events ORDER BY created_at")
        return self.sql("SELECT * FROM admin_audit_events WHERE event_type = :t ORDER BY created_at", t=event_type)

    def section(self, name: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        return self.ok(self.get(f"/admin/settings/{name}", headers))

    def field(self, section: str, key: str) -> dict[str, Any]:
        return next(f for f in self.section(section)["fields"] if f["key"] == key)

    def effective_settings(self) -> Any:
        """The settings object routes receive (after the per-process cache)."""
        from app.api.deps import get_effective_settings

        app = self.client.app

        class _Request:
            def __init__(self) -> None:
                self.app = app

        async def run() -> Any:
            return await get_effective_settings(_Request(), app.state.settings)  # type: ignore[arg-type,attr-defined]

        return self.api.run(run)


def _prepare(provider: FakeProvider) -> Callable[[FastAPI], None]:
    def prepare(app: FastAPI) -> None:
        app.state.ai_transport = httpx.MockTransport(provider)

    return prepare


@pytest.fixture
def admin_factory(api_factory: Callable[..., Api]) -> Iterator[Callable[..., Admin]]:  # noqa: F811
    created: list[Admin] = []

    def factory(**overrides: Any) -> Admin:
        provider = FakeProvider()
        values: dict[str, Any] = {
            "connector_encryption_key": ENCRYPTION_KEY,
            "audit_retention_interval_seconds": 0,
            "nvidia_api_key": API_KEY,
            "nvidia_model": MODEL,
            **overrides,
        }
        admin = Admin(api_factory(prepare=_prepare(provider), **values))
        admin.provider = provider
        created.append(admin)
        return admin

    yield factory
    if created:  # settings outlive the per-test user tables
        created[0].sql(f"DELETE FROM application_settings WHERE key IN {ADMIN_SETTING_KEYS}")
        created[0].sql("TRUNCATE installation_secrets")


@pytest.fixture
def admin(admin_factory: Callable[..., Admin]) -> Admin:
    return admin_factory()
