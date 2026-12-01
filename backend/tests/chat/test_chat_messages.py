"""Messages: ordering, idempotency, one reply at a time, validation, rate limits, cancel, search (Module 14)."""

import uuid
from typing import Any

from tests.chat.conftest import QUESTION, Chat


def hold_turns(chat: Chat) -> list[Any]:
    """Keep submitted turns from starting (as if the background runner were busy)."""
    held: list[Any] = []
    chat.runner.submit_turn = held.append  # type: ignore[method-assign]
    return held


def test_messages_are_ordered_without_gaps(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    for _ in range(2):
        chat.happy_path()
        assert chat.ask(session["id"], QUESTION, headers)["status"] == "completed"
    page = chat.messages(session["id"], headers)
    assert [(m["sequence_number"], m["role"]) for m in page["items"]] == [
        (1, "user"), (2, "assistant"), (3, "user"), (4, "assistant")]
    assert page["has_more"] is False
    assert page["items"][1]["parent_message_id"] == page["items"][0]["id"]
    assert page["items"][0]["status"] == "completed" and page["items"][0]["content"] == QUESTION

    older = chat.messages(session["id"], headers, "?before=3&limit=1")
    assert [m["sequence_number"] for m in older["items"]] == [2] and older["has_more"] is True
    newer = chat.messages(session["id"], headers, "?after=2")
    assert [m["sequence_number"] for m in newer["items"]] == [3, 4]


def test_resending_with_the_same_client_id_starts_nothing(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    first = chat.g.ok(chat.send(session["id"], QUESTION, headers, client_message_id="client-msg-0001"), 202)
    chat.wait()
    requests = len(chat.g.provider.requests)
    again = chat.g.ok(chat.send(session["id"], QUESTION, headers, client_message_id="client-msg-0001"), 202)
    chat.wait()
    assert again["replayed"] is True and first["replayed"] is False
    assert again["user_message"]["id"] == first["user_message"]["id"]
    assert again["assistant_message"]["id"] == first["assistant_message"]["id"]
    assert again["assistant_message"]["status"] == "completed"
    assert len(chat.g.provider.requests) == requests
    assert len(chat.sql_requests()) == 1
    assert len(chat.messages(session["id"], headers)["items"]) == 2


def test_one_reply_at_a_time_and_cancel_before_it_starts(chat: Chat) -> None:
    held = hold_turns(chat)
    _, headers = chat.chatter()
    session = chat.create(headers)
    sent = chat.g.ok(chat.send(session["id"], QUESTION, headers), 202)
    assert sent["assistant_message"]["status"] == "pending"
    assert sent["assistant_message"]["actions"]["can_cancel"] is True
    busy = chat.send(session["id"], "And by product?", headers)
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "CHAT_SESSION_BUSY"
    assert chat.g.ok(chat.g.get(f"/chat/sessions/{session['id']}", headers))["processing"] is True

    cancelled = chat.g.ok(chat.g.post(f"/chat/messages/{sent['assistant_message']['id']}/cancel", None, headers))
    assert cancelled["status"] == "cancelled" and cancelled["failure_category"] == "cancelled"
    assert cancelled["actions"]["can_retry"] is True
    # The cancelled turn never starts, even if the runner gets to it afterwards.
    requests = len(chat.g.provider.requests)
    chat.g.api.run(chat.runner._run, held[0], False)  # noqa: SLF001
    assert chat.message(sent["assistant_message"]["id"], headers)["status"] == "cancelled"
    assert len(chat.g.provider.requests) == requests
    again = chat.g.post(f"/chat/messages/{sent['assistant_message']['id']}/cancel", None, headers)
    assert again.status_code == 409
    # The conversation accepts the next question.
    assert chat.send(session["id"], "And by product?", headers).status_code == 202


def test_a_reply_cannot_be_cancelled_once_the_query_may_run(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    reply = chat.ask(session["id"], QUESTION, headers)
    assert reply["actions"]["can_cancel"] is False
    response = chat.g.post(f"/chat/messages/{reply['id']}/cancel", None, headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "CHAT_MESSAGE_NOT_CANCELLABLE"
    # A user message is never cancellable.
    user_message = chat.messages(session["id"], headers)["items"][0]
    assert chat.g.post(f"/chat/messages/{user_message['id']}/cancel", None, headers).status_code == 409


def test_cancel_is_honoured_while_the_question_is_being_understood(chat: Chat) -> None:
    held = hold_turns(chat)
    _, headers = chat.chatter()
    session = chat.create(headers)
    sent = chat.g.ok(chat.send(session["id"], QUESTION, headers), 202)
    message_id = sent["assistant_message"]["id"]
    # The turn has started (processing, understanding): the cancel flag is set and honoured before execution.
    chat.g.api.sql("UPDATE chat_messages SET status = 'processing', stage = 'understanding_question' WHERE id = :id",
                   id=message_id)
    flagged = chat.g.ok(chat.g.post(f"/chat/messages/{message_id}/cancel", None, headers))
    assert flagged["status"] == "processing" and flagged["actions"]["can_cancel"] is False
    chat.g.api.sql("UPDATE chat_messages SET status = 'pending', stage = NULL WHERE id = :id", id=message_id)
    chat.happy_path()
    chat.g.api.run(chat.runner._run, held[0], False)  # noqa: SLF001
    final = chat.message(message_id, headers)
    assert final["status"] == "cancelled" and final["failure_category"] == "cancelled", final
    assert chat.sql_requests() == []  # nothing reached the company API


def test_message_text_is_validated(chat_factory: Any) -> None:
    chat = chat_factory(chat_max_message_chars=50)
    _, headers = chat.chatter()
    session = chat.create(headers)
    for body, status in (({"message": "   "}, 422), ({"message": "x" * 51}, 422),
                         ({"message": "bad\x00text"}, 422), ({"message": "ok", "sql": "SELECT 1"}, 422),
                         ({"message": "ok", "client_message_id": "short"}, 422)):
        response = chat.g.post(f"/chat/sessions/{session['id']}/messages", body, headers)
        assert response.status_code == status, (body, response.text)
    assert chat.messages(session["id"], headers)["items"] == []


def test_markup_is_stored_and_returned_as_plain_text(chat: Chat) -> None:
    held = hold_turns(chat)
    _, headers = chat.chatter()
    session = chat.create(headers)
    text = "<img src=x onerror=alert(1)> revenue?"
    sent = chat.g.ok(chat.send(session["id"], text, headers), 202)
    assert held and sent["user_message"]["content"] == text  # the interface renders it as text, never as HTML
    assert chat.g.get(f"/chat/sessions/{session['id']}", headers).headers["content-type"].startswith("application/json")


def test_sending_is_rate_limited_per_user(chat_factory: Any) -> None:
    chat = chat_factory(chat_rate_limit_per_user=2)
    hold_turns(chat)
    _, headers = chat.chatter()
    sessions = [chat.create(headers) for _ in range(3)]
    assert chat.send(sessions[0]["id"], QUESTION, headers).status_code == 202
    assert chat.send(sessions[1]["id"], QUESTION, headers).status_code == 202
    limited = chat.send(sessions[2]["id"], QUESTION, headers)
    assert limited.status_code == 429 and "retry-after" in {k.lower() for k in limited.headers}


def test_history_search_finds_only_your_messages(chat: Chat) -> None:
    _, headers = chat.chatter()
    _, other = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    hits = chat.g.ok(chat.g.get("/chat/search?q=highest%20reven", headers))
    assert hits["total"] >= 1
    hit = hits["items"][0]
    assert hit["session_id"] == session["id"] and "highest" in hit["snippet"].lower()
    assert chat.g.ok(chat.g.get("/chat/search?q=Kerala", headers))["total"] == 1  # the answer text
    assert chat.g.ok(chat.g.get("/chat/search?q=regions", other))["total"] == 0
    # Query syntax is never passed through to PostgreSQL.
    for q in ("a & b", "!!", "x:*", "'); DROP", "(", "%_"):
        assert chat.g.get(f"/chat/search?q={q}", headers).status_code == 200
    archived_only = chat.g.ok(chat.g.get("/chat/search?q=regions&session_status=archived", headers))
    assert archived_only["total"] == 0


def test_concurrent_sends_get_one_reply_slot(chat: Chat) -> None:
    import asyncio

    from app.conversations.policies.limits import ChatLimits
    from app.conversations.schemas.api import SendMessageRequest
    from app.conversations.services.message_service import ChatMessageService
    from app.core.exceptions import AppError
    from app.models.user import User

    user_id, headers = chat.chatter()
    session = chat.create(headers)
    app = chat.g.client.app
    limits = ChatLimits.from_settings(app.state.settings)  # type: ignore[attr-defined]

    async def send(text: str) -> str:
        async with app.state.database.session() as db:  # type: ignore[attr-defined]
            user = await db.get(User, user_id)
            try:
                await ChatMessageService(db, limits=limits).submit(user, uuid.UUID(session["id"]),
                                                                   SendMessageRequest(message=text))
                return "sent"
            except AppError as exc:
                return exc.code

    async def both() -> list[str]:
        return list(await asyncio.gather(*(send(f"{QUESTION} {i}") for i in range(4))))

    outcomes = chat.g.api.run(both)
    assert sorted(outcomes) == ["CHAT_SESSION_BUSY"] * 3 + ["sent"], outcomes
    numbers = [m["sequence_number"] for m in chat.messages(session["id"], headers)["items"]]
    assert numbers == [1, 2]


def test_process_message_answers_in_one_call(chat: Chat) -> None:
    from app.conversations.orchestrators.conversation_orchestrator import ConversationOrchestrator
    from app.conversations.orchestrators.services import build_pipeline_services
    from app.conversations.policies.limits import ChatLimits

    user_id, headers = chat.chatter()
    session = chat.create(headers)
    app = chat.g.client.app
    chat.happy_path()

    async def run() -> Any:
        settings = app.state.settings  # type: ignore[attr-defined]
        async with app.state.database.session() as db:  # type: ignore[attr-defined]
            services = build_pipeline_services(app.state, settings, db)  # type: ignore[attr-defined]
            orchestrator = ConversationOrchestrator(db, services, limits=ChatLimits.from_settings(settings))
            return await orchestrator.process_message(uuid.UUID(session["id"]), user_id, QUESTION)

    sent = chat.g.api.run(run)
    assert sent.assistant_message.status == "completed", sent
    assert sent.assistant_message.message_type == "business_answer"
    assert len(chat.sql_requests()) == 1
