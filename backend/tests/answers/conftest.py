"""Fixtures for Module 13 API tests: the real app on PostgreSQL with Modules 09-12 underneath.

A real stored business intent, a stored generation, a real Module 11 approval
and a real Module 12 execution (company API mocked by ``FakeCompanyApi``) are
created for every answer. The model is ``FakeProvider`` (``httpx.MockTransport``)
answering with queued JSON replies, so no live AI provider or key is needed.
"""

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from httpx import Response

from app.ai.sql_security.services.inspector import sql_sha256
from tests.ai.conftest import completion, provider_api  # noqa: F401  (fixture)
from tests.auth.conftest import api_factory  # noqa: F401  (fixture)
from tests.query_execution.conftest import EXECUTE, Runner, envelope, runner_factory  # noqa: F401  (fixture)
from tests.sql_security.conftest import GOOD_SQL, VIEW_SQL_POLICY, guard_factory  # noqa: F401  (fixture)

ANSWER = (*EXECUTE, "ai.answer.generate")
QUESTION = "Which regions have the highest revenue?"


def intent_body(schema_id: str, version: int, *, intent_type: str = "ranking", question: str = QUESTION,
                extra_metrics: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "intent_id": str(uuid.uuid4()), "original_question": question, "normalized_question": question.lower(),
        "intent_type": intent_type, "confidence": 0.92, "requires_clarification": False,
        "schema_source_id": schema_id, "schema_version": version,
        "requested_metrics": [{"name": "revenue", "column": {"table": "sales.orders", "column": "total_amount"},
                               "aggregation": "sum", "definition_source": "schema_column"}, *(extra_metrics or [])],
        "requested_dimensions": [{"name": "region", "column": {"table": "sales.customers", "column": "region"}}],
        "aggregation": {"sorting": [{"target": "revenue", "direction": "desc"}], "limit": 5},
        "permission_context": {"status": "allowed", "policy_revision": 1},
    }


class Answers(Runner):
    # --- setup ------------------------------------------------------------------------------------

    def answerer(self, *extra: str, policy: dict[str, Any] | None = VIEW_SQL_POLICY,
                 keys: tuple[str, ...] = ANSWER) -> tuple[uuid.UUID, dict[str, str]]:
        return self.g.member(*keys, *extra, policy=policy)

    def stored_intent(self, user_id: uuid.UUID, **body: Any) -> str:
        intent = intent_body(self.g.schema_id, self.g.schema_version(), **body)
        self.g.api.sql(
            "INSERT INTO business_intents (id, user_id, schema_source_id, schema_version, status, policy_revision, "
            "intent) VALUES (:id, :user_id, :schema_id, :version, 'understood', 1, CAST(:intent AS jsonb))",
            id=intent["intent_id"], user_id=user_id, schema_id=self.g.schema_id, version=intent["schema_version"],
            intent=json.dumps(intent),
        )
        return str(intent["intent_id"])

    def generation(self, user_id: uuid.UUID, intent_id: str | None, sql: str = GOOD_SQL) -> str:
        generation_id = uuid.uuid4()
        self.g.api.sql(
            "INSERT INTO sql_generations (id, user_id, schema_source_id, schema_version, intent_id, intent_record_id, "
            "dialect, generated_sql, sql_sha256, generation_status, validation_status, prompt_version, "
            "generation_attempts, latency_ms, policy_revision) VALUES (:id, :user_id, :schema_id, :version, :intent, "
            ":intent_record, 'postgres', :sql, :sha, 'generated', 'passed', 'sql-generation-v1', 1, 5, 1)",
            id=generation_id, user_id=user_id, schema_id=self.g.schema_id, version=self.g.schema_version(),
            intent=intent_id or str(uuid.uuid4()), intent_record=intent_id, sql=sql, sha=sql_sha256(sql),
        )
        return str(generation_id)

    def executed(self, rows: list[dict[str, Any]] | None = None, *, user: tuple[uuid.UUID, dict[str, str]] | None = None,
                 with_intent: bool = True, body: Any = None, **intent: Any) -> tuple[uuid.UUID, dict[str, str], str]:
        """A succeeded (or, with ``body``, any) execution of an approved query with a stored intent."""
        user_id, headers = user or self.answerer()
        intent_id = self.stored_intent(user_id, **intent) if with_intent else None
        validation = self.g.validated(self.generation(user_id, intent_id), headers)
        assert validation["status"] == "approved", validation
        if body is not None:
            self.reply(body)
        else:
            self.reply(envelope(rows if rows is not None else REGION_ROWS))
        execution = self.run(validation["approval"]["approval_id"], headers)
        return user_id, headers, str(execution["execution_id"])

    # --- model ------------------------------------------------------------------------------------

    def model_says(self, *replies: dict[str, Any] | str) -> None:
        provider = self.g.provider
        self.g._fresh_queue()
        provider.queue.clear()
        for reply in replies:
            content = reply if isinstance(reply, str) else json.dumps(reply)
            provider.reply(200, completion(content))

    def model_fails(self, status: int = 503) -> None:
        self.g._fresh_queue()
        self.g.provider.queue.clear()
        self.g.provider.reply(status, {"error": {"message": "unavailable"}})

    def answer_requests(self) -> list[dict[str, Any]]:
        bodies = [json.loads(r.content) for r in self.g.provider.requests if r.url.path.endswith("/chat/completions")]
        return [b for b in bodies if "business data explanation assistant" in b["messages"][0]["content"]]

    # --- API --------------------------------------------------------------------------------------

    def generate(self, execution_id: str, headers: dict[str, str], **extra: Any) -> Response:
        return self.g.post("/ai/answers/generate", {"execution_id": execution_id, **extra}, headers=headers)

    def answer(self, execution_id: str, headers: dict[str, str]) -> dict[str, Any]:
        return self.g.ok(self.generate(execution_id, headers))

    def get_answer(self, answer_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/answers/{answer_id}", headers=headers)

    def regenerate(self, answer_id: str, headers: dict[str, str]) -> Response:
        return self.g.post(f"/ai/answers/{answer_id}/regenerate", None, headers=headers)

    def list_answers(self, execution_id: str, headers: dict[str, str]) -> Response:
        return self.g.get(f"/ai/executions/{execution_id}/answers", headers=headers)

    def answer_records(self) -> list[Any]:
        return self.g.api.sql("SELECT * FROM ai_answer_records ORDER BY created_at")

    def answer_events(self, event_type: str | None = None) -> list[Any]:
        if event_type is None:
            return self.g.api.sql("SELECT * FROM ai_answer_events ORDER BY created_at")
        return self.g.api.sql("SELECT * FROM ai_answer_events WHERE event_type = :t ORDER BY created_at", t=event_type)


# JSON numbers, as a company API sends them (Module 12 normalises decimals to exact strings).
REGION_ROWS = [{"region": "Kerala", "revenue": 125000.5}, {"region": "Goa", "revenue": 42000},
               {"region": "Delhi", "revenue": 18000}]


def good_reply(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "status": "answered",
        "direct_answer": "Kerala has the highest revenue at 125,000.50, followed by Goa at 42,000.",
        "summary": "Three regions were returned. Kerala accounts for 67.6% of total revenue.",
        "key_findings": [{"title": "Kerala leads", "explanation": "Kerala has the highest revenue (125,000.50).",
                          "finding_type": "ranking", "statement_type": "observed", "fact_ids": ["F2"],
                          "supporting_column": "revenue", "metric": "revenue", "row_refs": [0]}],
        "caveats": [],
    }
    body.update(overrides)
    return body


@pytest.fixture
def answers_factory(runner_factory: Callable[..., Runner]) -> Callable[..., Answers]:  # noqa: F811
    def factory(**overrides: Any) -> Answers:
        return Answers(runner_factory(**overrides).g)

    return factory


@pytest.fixture
def answers(answers_factory: Callable[..., Answers]) -> Answers:
    return answers_factory()
