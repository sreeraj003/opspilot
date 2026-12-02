"""Status stream (SSE replay and reconnection) and the housekeeping sweep: stuck turns, clarifications, retention."""

from typing import Any

from tests.chat.conftest import QUESTION, Chat
from tests.chat.test_chat_messages import hold_turns
from tests.understanding.conftest import llm_reply

# --- stream --------------------------------------------------------------------------------------------------


def test_stream_replays_events_and_resumes_after_the_last_one(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    reply = chat.ask(session["id"], QUESTION, headers)
    events = chat.stream(reply["id"], headers)
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["event_type"] == "completed" and events[-1]["payload"]["status"] == "completed"
    assert all(e["message_id"] == reply["id"] for e in events)
    # Nothing in the events is SQL, rows or answer text.
    text = str(events)
    assert "SELECT" not in text and "Kerala" not in text

    after = chat.stream(reply["id"], headers, after=4)
    assert [e["sequence"] for e in after] == [e["sequence"] for e in events if e["sequence"] > 4]
    resumed = chat.stream(reply["id"], headers, last_event_id=events[-2]["id"])
    assert [e["event_type"] for e in resumed] == ["completed"]
    assert chat.stream(reply["id"], headers, after=events[-1]["sequence"]) == []


def test_the_reply_is_stored_whether_or_not_anyone_streams(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    sent = chat.g.ok(chat.send(session["id"], QUESTION, headers), 202)
    chat.wait()  # no stream was ever opened
    assert chat.message(sent["assistant_message"]["id"], headers)["status"] == "completed"


def test_stream_of_a_clarification_ends_with_the_question(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.script(llm_reply(intent_type="metric_lookup", unmapped_concepts=["profit"]))
    asked = chat.ask(session["id"], "What is our profit?", headers)
    events = chat.stream(asked["id"], headers)
    assert events[-1]["event_type"] == "clarification_required" and events[-1]["payload"]["round"] == 1


def test_stream_is_private(chat: Chat) -> None:
    _, headers = chat.chatter()
    _, other = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    reply = chat.ask(session["id"], QUESTION, headers)
    assert chat.g.client.get(f"/api/v1/chat/messages/{reply['id']}/events", headers=other).status_code == 404
    assert chat.g.client.get(f"/api/v1/chat/messages/{reply['id']}/events").status_code == 401


# --- stuck turns -----------------------------------------------------------------------------------------------


def stuck(chat: Chat, stage: str) -> tuple[dict[str, str], str]:
    hold_turns(chat)
    _, headers = chat.chatter()
    session = chat.create(headers)
    sent = chat.g.ok(chat.send(session["id"], QUESTION, headers), 202)
    message_id = sent["assistant_message"]["id"]
    chat.g.api.sql("UPDATE chat_messages SET status = 'processing', stage = :stage WHERE id = :id",
                   stage=stage, id=message_id)
    return headers, message_id


def test_a_turn_stopped_before_execution_is_marked_interrupted(chat: Chat) -> None:
    headers, message_id = stuck(chat, "generating_sql")
    assert chat.sweep().interrupted == 0  # not stale yet
    chat.clock.advance(seconds=601)
    assert chat.sweep().interrupted == 1
    message = chat.message(message_id, headers)
    assert message["status"] == "failed" and message["failure_category"] == "interrupted"
    assert chat.chat_events("message_failed")[0].details == {"swept": True}
    assert chat.g.provider.requests == [] or chat.sql_requests() == []


def test_a_turn_stopped_while_executing_has_an_unknown_outcome(chat: Chat) -> None:
    headers, message_id = stuck(chat, "executing_query")
    chat.clock.advance(seconds=601)
    chat.sweep()
    message = chat.message(message_id, headers)
    assert message["failure_category"] == "execution_outcome_unknown"
    assert message["actions"]["can_retry"] is False
    assert chat.sql_requests() == []  # nothing is re-run
    # The conversation is usable again.
    session_id = message["session_id"]
    assert chat.g.ok(chat.g.get(f"/chat/sessions/{session_id}", headers))["processing"] is False


def test_running_turns_are_not_swept(chat: Chat) -> None:
    _, message_id = stuck(chat, "understanding_question")
    import uuid

    chat.runner._active.add(uuid.UUID(message_id))  # noqa: SLF001 - as while the runner works on it
    chat.clock.advance(seconds=601)
    assert chat.sweep().interrupted == 0
    chat.runner._active.clear()  # noqa: SLF001


def test_unanswered_clarifications_expire(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.script(llm_reply(intent_type="metric_lookup", unmapped_concepts=["profit"]))
    asked = chat.ask(session["id"], "What is our profit?", headers)
    assert chat.sweep().clarifications_expired == 0
    chat.clock.advance(minutes=61)
    assert chat.sweep().clarifications_expired == 1
    closed = chat.message(asked["id"], headers)
    assert closed["status"] == "cancelled" and closed["failure_category"] == "clarification_expired"


# --- retention (Module 17 setting) ----------------------------------------------------------------------------------


def test_deleted_conversations_are_removed_at_the_next_sweep(chat: Chat) -> None:
    _, headers = chat.chatter()
    kept = chat.create(headers)
    removed = chat.create(headers)
    chat.happy_path()
    reply = chat.ask(removed["id"], QUESTION, headers)
    assert chat.g.delete(f"/chat/sessions/{removed['id']}", headers).status_code == 204
    assert chat.sweep().sessions_purged == 1
    assert chat.g.api.sql("SELECT id FROM chat_sessions WHERE id = :id", id=removed["id"]) == []
    assert chat.g.api.sql("SELECT id FROM chat_messages WHERE session_id = :id", id=removed["id"]) == []
    assert chat.g.api.sql("SELECT id FROM chat_message_artifacts WHERE message_id = :id", id=reply["id"]) == []
    assert chat.g.api.sql("SELECT id FROM chat_sessions WHERE id = :id", id=kept["id"])
    # The module records the conversation pointed to follow their own retention.
    assert chat.g.ok(chat.g.get(f"/ai/answers/{reply['answer_id']}", headers))["delivery"] == "delivered"
    purged = chat.chat_events("sessions_purged")
    assert purged and purged[0].details["sessions"] == 1
    # The audit trail of the removed conversation is kept.
    assert chat.chat_events("message_completed")


def test_conversation_retention_period_from_the_settings(chat: Chat) -> None:
    _, headers = chat.chatter()
    old = chat.create(headers)
    recent = chat.create(headers)
    chat.g.api.sql("UPDATE chat_sessions SET last_message_at = now() - interval '40 days' WHERE id = :id",
                   id=old["id"])
    assert chat.sweep().sessions_purged == 0  # no retention period: conversations are kept
    chat.g.ok(chat.g.put("/admin/settings/retention", {"values": {"conversation_retention_days": 30}}))
    assert chat.sweep().sessions_purged == 1
    remaining = {row.id for row in chat.g.api.sql("SELECT id FROM chat_sessions")}
    assert {str(r) for r in remaining} == {recent["id"]}
    assert chat.chat_events("sessions_purged")[-1].details == {"sessions": 1, "retention_days": 30}


def test_retention_never_removes_a_conversation_that_is_answering(chat: Chat) -> None:
    hold_turns(chat)
    _, headers = chat.chatter()
    busy = chat.create(headers)
    chat.g.ok(chat.send(busy["id"], QUESTION, headers), 202)
    chat.g.api.sql("UPDATE chat_sessions SET status = 'deleted', deleted_at = now() WHERE id = :id", id=busy["id"])
    assert chat.sweep().sessions_purged == 0
    assert chat.g.api.sql("SELECT id FROM chat_sessions WHERE id = :id", id=busy["id"])


def test_retention_setting_is_validated(chat: Chat) -> None:
    for value in (0, 4000, "ten"):
        response = chat.g.put("/admin/settings/retention", {"values": {"conversation_retention_days": value}})
        assert response.status_code == 422, (value, response.text)


def test_sweep_runs_in_the_background_when_enabled(chat_factory: Any) -> None:
    chat = chat_factory(chat_sweep_interval_seconds=1)
    assert chat.runner._sweep_task is not None  # noqa: SLF001
