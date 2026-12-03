"""Fixtures for Module 14 tests: the real app on PostgreSQL with Modules 09-13 and 15 underneath.

``Chat`` builds on the Module 13 harness: a registered schema, an active
connector whose company API is ``FakeCompanyApi`` and an AI provider answered
by ``FakeProvider`` (``httpx.MockTransport``). Every conversational turn runs
the real pipeline: Module 09 understanding, Module 10 generation, Module 11
validation (a new approval), Module 12 execution, Module 13 answer and the
Module 15 chart recommendation. Turns run in the background runner on the
application's event loop; ``wait`` blocks until they are finished.
"""

import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import Response

from tests.ai.conftest import completion, provider_api  # noqa: F401  (fixture)
from tests.answers.conftest import REGION_ROWS, Answers, good_reply
from tests.auth.conftest import api_factory  # noqa: F401  (fixture)
from tests.query_execution.conftest import envelope, runner_factory  # noqa: F401  (fixture)
from tests.sql_generation.conftest import RANKING_INTERPRETATION, sql_reply
from tests.sql_security.conftest import VIEW_SQL_POLICY, guard_factory  # noqa: F401  (fixture)
from tests.understanding.conftest import llm_reply

pytestmark = pytest.mark.postgres

CHAT_KEYS = ("ai.chat.use", "ai.question.understand", "ai.sql.generate", "ai.sql.validate", "ai.sql.execute",
             "ai.answer.generate", "ai.visualization.use")
QUESTION = "Which regions have the highest revenue?"
ACTIVE = ("pending", "processing")
CHAT_TABLES = "chat_message_events, chat_message_artifacts, chat_messages, chat_sessions"


class ChatClock:
    def __init__(self) -> None:
        self.offset = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


class Chat(Answers):
    clock: ChatClock

    # --- users ----------------------------------------------------------------------------------

    def chatter(self, *extra: str, keys: tuple[str, ...] = CHAT_KEYS,
                policy: dict[str, Any] | None = VIEW_SQL_POLICY) -> tuple[uuid.UUID, dict[str, str]]:
        return self.g.member(*keys, *extra, policy=policy)

    # --- model and company API ------------------------------------------------------------------------

    def script(self, *replies: dict[str, Any]) -> None:
        """Queue whole provider responses (``completion(...)`` bodies) for the next requests."""
        self.g._fresh_queue()
        self.g.provider.queue.clear()
        for reply in replies:
            self.g.provider.reply(200, reply)

    def happy_path(self, *, interpretation: dict[str, Any] | None = None, answer: dict[str, Any] | None = None,
                   rows: list[dict[str, Any]] | None = None) -> None:
        """Understanding, SQL and answer replies for one successful turn, and the company API's rows."""
        self.script(llm_reply(**(interpretation or RANKING_INTERPRETATION)), sql_reply(),
                    completion(json.dumps(answer or good_reply())))
        self.reply(envelope(rows if rows is not None else REGION_ROWS))

    def prompts(self) -> list[str]:
        out = []
        for request in self.g.provider.requests:
            if request.url.path.endswith("/chat/completions"):
                body = json.loads(request.content)
                out.append("\n".join(m["content"] for m in body["messages"]))
        return out

    # --- API --------------------------------------------------------------------------------------

    def create(self, headers: dict[str, str], **body: Any) -> dict[str, Any]:
        return self.g.ok(self.g.post("/chat/sessions", {"schema_source_id": self.g.schema_id, **body}, headers), 201)

    def send(self, session_id: str, message: str, headers: dict[str, str], **extra: Any) -> Response:
        return self.g.post(f"/chat/sessions/{session_id}/messages", {"message": message, **extra}, headers)

    def ask(self, session_id: str, message: str, headers: dict[str, str], **extra: Any) -> dict[str, Any]:
        """Send a message and wait for its reply; returns the finished assistant message."""
        sent = self.g.ok(self.send(session_id, message, headers, **extra), 202)
        self.wait()
        return self.message(sent["assistant_message"]["id"], headers)

    def message(self, message_id: str, headers: dict[str, str]) -> dict[str, Any]:
        return self.g.ok(self.g.get(f"/chat/messages/{message_id}", headers))

    def messages(self, session_id: str, headers: dict[str, str], query: str = "") -> dict[str, Any]:
        return self.g.ok(self.g.get(f"/chat/sessions/{session_id}/messages{query}", headers))

    def artifacts(self, message_id: str, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
        body = self.g.ok(self.g.get(f"/chat/messages/{message_id}/artifacts", headers))
        return {item["artifact_type"]: item for item in body["items"]}

    def stream(self, message_id: str, headers: dict[str, str], after: int = 0,
               last_event_id: str | None = None) -> list[dict[str, Any]]:
        extra = {"Last-Event-ID": last_event_id} if last_event_id else {}
        response = self.g.client.get(f"/api/v1/chat/messages/{message_id}/events?after={after}",
                                     headers={**headers, **extra})
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        events = []
        for block in response.text.split("\n\n"):
            data = [line[6:] for line in block.split("\n") if line.startswith("data: ")]
            if data:
                events.append(json.loads("".join(data)))
        return events

    # --- background work --------------------------------------------------------------------------

    @property
    def runner(self) -> Any:
        return self.g.client.app.state.chat_runner  # type: ignore[attr-defined]

    def wait(self, timeout: float = 30.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.g.api.run(self.runner.wait_idle, 5.0)
            if not self.runner._tasks:
                return
        raise AssertionError("conversation turns did not finish")

    def sweep(self) -> Any:
        return self.g.api.run(self.runner.sweep_now)

    # --- database -----------------------------------------------------------------------------------

    def chat_events(self, event_type: str | None = None) -> list[Any]:
        if event_type is None:
            return self.g.api.sql("SELECT * FROM chat_events ORDER BY created_at")
        return self.g.api.sql("SELECT * FROM chat_events WHERE event_type = :t ORDER BY created_at", t=event_type)

    def row(self, message_id: str) -> Any:
        return self.g.api.sql("SELECT * FROM chat_messages WHERE id = :id", id=message_id)[0]


@pytest.fixture
def chat_factory(runner_factory: Callable[..., Any]) -> Callable[..., Chat]:  # noqa: F811
    created: list[Chat] = []

    def factory(**overrides: Any) -> Chat:
        clock = ChatClock()
        # Most tests cover the interpreted flow (understanding, then SQL); the direct flow sets this to True.
        values = {"chat_sweep_interval_seconds": 0, "chat_direct_questions": False, **overrides}
        chat = Chat(runner_factory(**values).g)
        chat.clock = clock
        chat.g.client.app.state.chat_clock = clock  # type: ignore[attr-defined]
        created.append(chat)
        return chat

    yield factory
    for chat in created:
        chat.wait()
    if created:
        created[0].g.api.sql(f"TRUNCATE {CHAT_TABLES} CASCADE")


@pytest.fixture
def chat(chat_factory: Callable[..., Chat]) -> Chat:
    return chat_factory()
