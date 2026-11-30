"""Fixtures for Module 12: the real app on PostgreSQL, the Module 11 guard and the Module 07 connector,
with the company API mocked by ``FakeCompanyApi`` (``httpx.MockTransport``). No test reaches a real
company database or API.
"""

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from httpx import Response

from tests.ai.conftest import provider_api  # noqa: F401  (fixture)
from tests.auth.conftest import api_factory  # noqa: F401  (fixture)
from tests.sql_security.conftest import GOOD_SQL, VIEW_SQL_POLICY, Guard, guard_factory  # noqa: F401  (fixture)

EXECUTE = ("ai.sql.generate", "ai.sql.validate", "ai.sql.execute")
ROWS = [{"region": "Kerala", "revenue": 125000.10}]


def envelope(rows: list[dict[str, Any]] | None = None, **metadata: Any) -> dict[str, Any]:
    return {"success": True, "data": ROWS if rows is None else rows,
            "metadata": {"execution_time_ms": 45, **metadata}}


class Runner:
    def __init__(self, guard: Guard) -> None:
        self.g = guard

    # --- setup ------------------------------------------------------------------------------------

    def member(self, *extra: str, policy: dict[str, Any] | None = VIEW_SQL_POLICY,
               keys: tuple[str, ...] = EXECUTE) -> tuple[uuid.UUID, dict[str, str]]:
        return self.g.member(*keys, *extra, policy=policy)

    def approve(self, sql: str = GOOD_SQL, *, user: tuple[uuid.UUID, dict[str, str]] | None = None,
                **member: Any) -> tuple[uuid.UUID, dict[str, str], str]:
        user_id, headers = user or self.member(**member)
        body = self.g.validated(self.g.stored_generation(user_id, sql), headers)
        assert body["status"] == "approved", body
        return user_id, headers, body["approval"]["approval_id"]

    def reply(self, body: Any = None, *, status: int = 200, raw: bytes | None = None,
              content_type: str = "application/json") -> None:
        self.g.company.reply(status, envelope() if body is None else body, raw=raw, content_type=content_type)

    def fail(self, exc: Exception) -> None:
        self.g.company.fail(exc)

    # --- API --------------------------------------------------------------------------------------

    def execute(self, approval_id: str, headers: dict[str, str]) -> Response:
        return self.g.post(f"/ai/sql/approvals/{approval_id}/execute", None, headers=headers)

    def run(self, approval_id: str, headers: dict[str, str]) -> dict[str, Any]:
        return self.g.ok(self.execute(approval_id, headers))

    def result(self, execution_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/sql/executions/{execution_id}", headers=headers)

    def metadata(self, execution_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/sql/executions/{execution_id}/metadata", headers=headers)

    def history(self, headers: dict[str, str], query: str = "") -> Response:
        return self.g.get(f"/ai/sql/executions{query}", headers=headers)

    def export(self, execution_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/sql/executions/{execution_id}/export", headers=headers)

    # --- database ---------------------------------------------------------------------------------

    def records(self) -> list[Any]:
        return self.g.api.sql("SELECT * FROM sql_execution_records ORDER BY created_at")

    def events(self, event_type: str | None = None) -> list[Any]:
        if event_type is None:
            return self.g.api.sql("SELECT * FROM sql_execution_events ORDER BY created_at")
        return self.g.api.sql("SELECT * FROM sql_execution_events WHERE event_type = :t ORDER BY created_at", t=event_type)

    def sql_requests(self) -> list[httpx.Request]:
        return self.g.sql_requests()


@pytest.fixture
def runner_factory(guard_factory: Callable[..., Guard]) -> Callable[..., Runner]:  # noqa: F811
    def factory(**overrides: Any) -> Runner:
        return Runner(guard_factory(**overrides))

    return factory


@pytest.fixture
def runner(runner_factory: Callable[..., Runner]) -> Runner:
    return runner_factory()
