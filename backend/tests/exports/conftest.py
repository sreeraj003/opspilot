"""Fixtures for Module 16 API tests: the real app on PostgreSQL with Modules 09-15 underneath.

Every export is built from a real Module 12 execution of a real Module 11
approval (company API mocked by ``FakeCompanyApi``), with answers from the
mocked model (``FakeProvider``) and saved Module 15 visualizations. Files are
written to a per-test temporary export directory.
"""

import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from httpx import Response

from tests.ai.conftest import completion, provider_api  # noqa: F401  (fixture)
from tests.answers.conftest import REGION_ROWS, answers_factory, good_reply  # noqa: F401  (fixture)
from tests.auth.conftest import api_factory  # noqa: F401  (fixture)
from tests.query_execution.conftest import runner_factory  # noqa: F401  (fixture)
from tests.sql_security.conftest import VIEW_SQL_POLICY, Clock, guard_factory  # noqa: F401  (fixture)
from tests.visualizations.conftest import VISUALIZE, Visuals, visuals_factory  # noqa: F401  (fixture)

EXPORT_KEYS = (*VISUALIZE, "ai.sql.result.export")
EXPORT_POLICY: dict[str, Any] = {**VIEW_SQL_POLICY, "allow_export": True}


class Exports(Visuals):
    storage: Path
    clock: Clock

    def exporter(self, *extra: str, policy: dict[str, Any] | None = EXPORT_POLICY,
                 keys: tuple[str, ...] = EXPORT_KEYS) -> tuple[uuid.UUID, dict[str, str]]:
        return self.g.member(*keys, *extra, policy=policy)

    def result(self, rows: list[dict[str, Any]] | None = None, *, user: tuple[uuid.UUID, dict[str, str]] | None = None,
               **kwargs: Any) -> tuple[uuid.UUID, dict[str, str], str]:
        return self.ran(rows, user=user or self.exporter(), **kwargs)

    # --- API --------------------------------------------------------------------------------------

    def create(self, headers: dict[str, str], **body: Any) -> Response:
        return self.g.post("/exports", body, headers=headers)

    def created(self, headers: dict[str, str], status: int = 201, **body: Any) -> dict[str, Any]:
        return self.g.ok(self.create(headers, **body), status)

    def download(self, export_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/exports/{export_id}/download", headers=headers)

    def job(self, export_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/exports/{export_id}", headers=headers)

    def wait(self, export_id: str, headers: dict[str, str], timeout: float = 30) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            body = self.g.ok(self.g.get(f"/exports/{export_id}/status", headers=headers))
            if body["status"] not in ("pending", "running"):
                return body
            time.sleep(0.05)
        raise AssertionError("export did not finish")

    def answer_for(self, execution_id: str, headers: dict[str, str]) -> str:
        self.model_says(good_reply())
        return str(self.g.ok(self.generate(execution_id, headers))["answer_id"])

    def model_says(self, *replies: Any) -> None:
        import json

        self.g._fresh_queue()
        self.g.provider.queue.clear()
        for reply in replies:
            self.g.provider.reply(200, completion(reply if isinstance(reply, str) else json.dumps(reply)))

    def generate(self, execution_id: str, headers: dict[str, str]) -> Response:
        return self.g.post("/ai/answers/generate", {"execution_id": execution_id}, headers=headers)

    # --- database ---------------------------------------------------------------------------------

    def events(self, event_type: str | None = None) -> list[Any]:
        if event_type is None:
            return self.g.api.sql("SELECT * FROM export_events ORDER BY created_at")
        return self.g.api.sql("SELECT * FROM export_events WHERE event_type = :t ORDER BY created_at", t=event_type)

    def jobs(self) -> list[Any]:
        return self.g.api.sql("SELECT * FROM export_jobs ORDER BY created_at")

    def files(self) -> list[Path]:
        return sorted(p for p in self.storage.iterdir() if p.is_file()) if self.storage.exists() else []

    def revoke_export(self) -> None:
        """Switch exporting off for every test user with a mandatory deny_export restriction on their data
        (viewing stays allowed)."""
        deny = self.g.create_permission(f"sales.no_export.{uuid.uuid4().hex[:8]}", {"effect": "deny", "deny_export": True})
        for role_id in self.g.api.sql("SELECT id FROM roles WHERE key LIKE 'analyst%' AND deleted_at IS NULL"):
            self.g.grant_role_permissions(str(role_id[0]), deny)


@pytest.fixture
def exports_factory(visuals_factory: Callable[..., Visuals], tmp_path: Path) -> Iterator[Callable[..., Exports]]:  # noqa: F811
    def factory(**overrides: Any) -> Exports:
        storage = tmp_path / f"exports-{uuid.uuid4().hex[:6]}"
        values = {"export_storage_dir": str(storage), "export_cleanup_interval_seconds": 0, **overrides}
        exports = Exports(visuals_factory(**values).g)
        exports.storage = storage
        exports.clock = Clock()
        exports.g.api.client.app.state.export_clock = exports.clock  # type: ignore[attr-defined]
        created.append(exports)
        return exports

    created: list[Exports] = []
    yield factory
    if created:  # the export configuration is an application setting, which outlives the per-test user tables
        created[0].g.api.sql("DELETE FROM application_settings WHERE key = 'exports.config'")


@pytest.fixture
def exports(exports_factory: Callable[..., Exports]) -> Exports:
    return exports_factory()


__all__ = ["EXPORT_KEYS", "EXPORT_POLICY", "REGION_ROWS", "Exports"]
