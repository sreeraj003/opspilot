"""Fixtures for Module 15 API tests: the real app on PostgreSQL with Modules 09-13 underneath.

Every visualization is built from a real Module 12 execution of a real Module 11
approval (company API mocked by ``FakeCompanyApi``) with a stored business
intent. Drill-down tests continue into Module 10 SQL generation with the mocked
model (``FakeProvider``), so no live provider, key or company database is used.
"""

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from httpx import Response

from tests.ai.conftest import completion, provider_api  # noqa: F401  (fixture)
from tests.answers.conftest import REGION_ROWS, Answers, answers_factory, intent_body  # noqa: F401  (fixture)
from tests.auth.conftest import api_factory  # noqa: F401  (fixture)
from tests.query_execution.conftest import EXECUTE, envelope, runner_factory  # noqa: F401  (fixture)
from tests.sql_security.conftest import GOOD_SQL, VIEW_SQL_POLICY, guard_factory  # noqa: F401  (fixture)

VISUALIZE = (*EXECUTE, "ai.visualization.use", "ai.answer.generate")
MONTHLY_SQL = ("SELECT DATE_TRUNC('month', o.placed_at) AS month, SUM(o.total_amount) AS revenue FROM sales.orders AS o "
               "JOIN sales.customers AS c ON o.customer_id = c.id WHERE c.region = 'Kerala' "
               "GROUP BY DATE_TRUNC('month', o.placed_at) ORDER BY month LIMIT 12")
MONTHLY_ROWS = [{"month": "2026-08", "revenue": 118000}, {"month": "2026-09", "revenue": 121500.5},
                {"month": "2026-10", "revenue": 125000.1}, {"month": "2026-11", "revenue": 142000}]
MONTH_DIMENSION = {"name": "month", "column": {"table": "sales.orders", "column": "placed_at"}, "time_granularity": "month"}


class Visuals(Answers):
    def viewer(self, *extra: str, policy: dict[str, Any] | None = VIEW_SQL_POLICY,
               keys: tuple[str, ...] = VISUALIZE) -> tuple[uuid.UUID, dict[str, str]]:
        return self.g.member(*keys, *extra, policy=policy)

    def stored_intent(self, user_id: uuid.UUID, *, dimensions: list[dict[str, Any]] | None = None,  # type: ignore[override]
                      **body: Any) -> str:
        intent = intent_body(self.g.schema_id, self.g.schema_version(), **body)
        if dimensions is not None:
            intent["requested_dimensions"] = dimensions
        self.g.api.sql(
            "INSERT INTO business_intents (id, user_id, schema_source_id, schema_version, status, policy_revision, "
            "intent) VALUES (:id, :user_id, :schema_id, :version, 'understood', 1, CAST(:intent AS jsonb))",
            id=intent["intent_id"], user_id=user_id, schema_id=self.g.schema_id, version=intent["schema_version"],
            intent=json.dumps(intent),
        )
        return str(intent["intent_id"])

    def ran(self, rows: list[dict[str, Any]] | None = None, *, sql: str = GOOD_SQL,
            user: tuple[uuid.UUID, dict[str, str]] | None = None, with_intent: bool = True, body: Any = None,
            **intent: Any) -> tuple[uuid.UUID, dict[str, str], str]:
        user_id, headers = user or self.viewer()
        intent_id = self.stored_intent(user_id, **intent) if with_intent else None
        validation = self.g.validated(self.generation(user_id, intent_id, sql), headers)
        assert validation["status"] == "approved", validation
        self.reply(body if body is not None else envelope(rows if rows is not None else REGION_ROWS))
        execution = self.run(validation["approval"]["approval_id"], headers)
        return user_id, headers, str(execution["execution_id"])

    def monthly(self, **kwargs: Any) -> tuple[uuid.UUID, dict[str, str], str]:
        return self.ran(MONTHLY_ROWS, sql=MONTHLY_SQL, dimensions=[MONTH_DIMENSION], intent_type="trend_analysis",
                        question="Show monthly revenue", **kwargs)

    # --- API --------------------------------------------------------------------------------------

    def generate_viz(self, execution_id: str, headers: dict[str, str], **extra: Any) -> Response:
        return self.g.post("/ai/visualizations/generate", {"execution_id": execution_id, **extra}, headers=headers)

    def visuals(self, execution_id: str, headers: dict[str, str]) -> dict[str, Any]:
        return self.g.ok(self.generate_viz(execution_id, headers))

    def save(self, execution_id: str, config: dict[str, Any], headers: dict[str, str], **extra: Any) -> Response:
        return self.g.post("/ai/visualizations", {"execution_id": execution_id, "config": config, **extra},
                           headers=headers)

    def get_viz(self, visualization_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/visualizations/{visualization_id}", headers=headers)

    def patch_viz(self, visualization_id: str, body: dict[str, Any], headers: dict[str, str]) -> Response:
        return self.g.api.client.patch(f"/api/v1/ai/visualizations/{visualization_id}", json=body, headers=headers)

    def delete_viz(self, visualization_id: str, headers: dict[str, str]) -> Response:
        return self.g.api.client.delete(f"/api/v1/ai/visualizations/{visualization_id}", headers=headers)

    def list_viz(self, execution_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/executions/{execution_id}/visualizations", headers=headers)

    def drill(self, execution_id: str, column: str, value: Any, headers: dict[str, str], *, options: bool = False,
              **extra: Any) -> Response:
        path = "/ai/visualizations/drilldown/options" if options else "/ai/visualizations/drilldown"
        return self.g.post(path, {"execution_id": execution_id, "column": column, "value": value, **extra},
                           headers=headers)

    def viz_events(self, event_type: str | None = None) -> list[Any]:
        if event_type is None:
            return self.g.api.sql("SELECT * FROM ai_visualization_events ORDER BY created_at")
        return self.g.api.sql("SELECT * FROM ai_visualization_events WHERE event_type = :t ORDER BY created_at",
                              t=event_type)

    def saved_rows(self) -> list[Any]:
        return self.g.api.sql("SELECT * FROM ai_visualizations ORDER BY created_at")

    def sql_says(self, sql: str) -> None:
        from tests.sql_generation.conftest import sql_reply

        self.g._fresh_queue()
        self.g.provider.queue.clear()
        self.g.provider.reply(200, sql_reply(sql))


@pytest.fixture
def visuals_factory(runner_factory: Callable[..., Any]) -> Callable[..., Visuals]:  # noqa: F811
    def factory(**overrides: Any) -> Visuals:
        return Visuals(runner_factory(**overrides).g)

    return factory


@pytest.fixture
def visuals(visuals_factory: Callable[..., Visuals]) -> Visuals:
    return visuals_factory()


__all__ = ["MONTHLY_ROWS", "MONTHLY_SQL", "REGION_ROWS", "VISUALIZE", "Visuals", "completion", "envelope"]
