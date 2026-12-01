"""Conversation sessions: create, list, search, rename, archive, restore, delete, ownership (Module 14)."""

import uuid

from tests.chat.conftest import QUESTION, Chat


def test_session_lifecycle(chat: Chat) -> None:
    _, headers = chat.chatter()
    created = chat.create(headers)
    assert created["title"] == "New conversation" and created["status"] == "active"
    assert created["schema_source_id"] == chat.g.schema_id and created["schema_name"]
    assert created["message_count"] == 0 and created["processing"] is False

    renamed = chat.g.ok(chat.g.patch(f"/chat/sessions/{created['id']}", {"title": "  Revenue review  "}, headers))
    assert renamed["title"] == "Revenue review"

    archived = chat.g.ok(chat.g.patch(f"/chat/sessions/{created['id']}", {"status": "archived"}, headers))
    assert archived["status"] == "archived" and archived["archived_at"]
    assert chat.g.ok(chat.g.get("/chat/sessions", headers))["total"] == 0
    listed = chat.g.ok(chat.g.get("/chat/sessions?status=archived", headers))
    assert [s["id"] for s in listed["items"]] == [created["id"]]
    # An archived conversation is read-only until it is restored.
    refused = chat.send(created["id"], QUESTION, headers)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "CHAT_SESSION_ARCHIVED"

    restored = chat.g.ok(chat.g.patch(f"/chat/sessions/{created['id']}", {"status": "active"}, headers))
    assert restored["status"] == "active" and restored["archived_at"] is None

    assert chat.g.delete(f"/chat/sessions/{created['id']}", headers).status_code == 204
    assert chat.g.get(f"/chat/sessions/{created['id']}", headers).status_code == 404
    assert chat.g.ok(chat.g.get("/chat/sessions?status=all", headers))["total"] == 0
    events = {row.event_type for row in chat.chat_events()}
    assert {"session_created", "session_renamed", "session_archived", "session_restored",
            "session_deleted"} <= events, events


def test_first_question_names_the_conversation(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], "  Which regions have\nthe highest revenue?  ", headers)
    body = chat.g.ok(chat.g.get(f"/chat/sessions/{session['id']}", headers))
    assert body["title"] == QUESTION and body["message_count"] == 2
    # A title the user chose is kept.
    named = chat.create(headers, title="Quarterly")
    chat.happy_path()
    chat.ask(named["id"], QUESTION, headers)
    assert chat.g.ok(chat.g.get(f"/chat/sessions/{named['id']}", headers))["title"] == "Quarterly"


def test_list_is_ordered_by_activity_and_searchable(chat: Chat) -> None:
    _, headers = chat.chatter()
    first = chat.create(headers, title="Alpha")
    second = chat.create(headers, title="Beta")
    chat.happy_path()
    chat.ask(first["id"], "Which regions have the highest revenue?", headers)
    items = chat.g.ok(chat.g.get("/chat/sessions", headers))["items"]
    assert [s["id"] for s in items] == [first["id"], second["id"]]  # most recent activity first

    assert [s["id"] for s in chat.g.ok(chat.g.get("/chat/sessions?search=beta", headers))["items"]] == [second["id"]]
    # Searching matches what was said in a conversation, not only its title.
    by_content = chat.g.ok(chat.g.get("/chat/sessions?search=regions", headers))["items"]
    assert [s["id"] for s in by_content] == [first["id"]]
    page = chat.g.ok(chat.g.get("/chat/sessions?limit=1&offset=1", headers))
    assert page["total"] == 2 and [s["id"] for s in page["items"]] == [second["id"]]


def test_conversations_are_private_to_their_owner(chat: Chat) -> None:
    _, owner = chat.chatter()
    _, other = chat.chatter()
    session = chat.create(owner)
    chat.happy_path()
    reply = chat.ask(session["id"], QUESTION, owner)
    sid, mid = session["id"], reply["id"]
    for path in (f"/chat/sessions/{sid}", f"/chat/sessions/{sid}/messages", f"/chat/messages/{mid}",
                 f"/chat/messages/{mid}/artifacts", f"/chat/messages/{mid}/events"):
        response = chat.g.get(path, other)
        assert response.status_code == 404, (path, response.text)
    assert chat.g.patch(f"/chat/sessions/{sid}", {"title": "mine"}, other).status_code == 404
    assert chat.g.delete(f"/chat/sessions/{sid}", other).status_code == 404
    assert chat.send(sid, QUESTION, other).status_code == 404
    assert chat.g.post(f"/chat/messages/{mid}/cancel", None, other).status_code == 404
    assert chat.g.post(f"/chat/messages/{mid}/regenerate-answer", None, other).status_code == 404
    assert chat.g.ok(chat.g.get("/chat/sessions?status=all", other))["total"] == 0
    assert chat.g.ok(chat.g.get("/chat/search?q=regions", other))["total"] == 0
    # Not even the administrator reads another user's conversation through this API.
    assert chat.g.get(f"/chat/sessions/{sid}", chat.g.admin).status_code == 404
    assert chat.g.get(f"/chat/sessions/{uuid.uuid4()}", owner).status_code == 404


def test_conversations_need_the_chat_permission(chat: Chat) -> None:
    _, without = chat.chatter(keys=tuple(k for k in ("ai.question.understand", "ai.sql.generate", "ai.sql.validate",
                                                     "ai.sql.execute", "ai.answer.generate")))
    assert chat.g.get("/chat/sessions", without).status_code == 403
    assert chat.g.post("/chat/sessions", {"schema_source_id": chat.g.schema_id}, without).status_code == 403
    assert chat.g.client.get("/api/v1/chat/sessions").status_code == 401


def test_session_requests_are_validated(chat: Chat) -> None:
    _, headers = chat.chatter()
    missing = chat.g.post("/chat/sessions", {"schema_source_id": str(uuid.uuid4())}, headers)
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "CHAT_SCHEMA_UNAVAILABLE"
    bad = chat.g.post("/chat/sessions", {"schema_source_id": chat.g.schema_id, "title": "two\nlines"}, headers)
    assert bad.status_code == 422
    unknown = chat.g.post("/chat/sessions", {"schema_source_id": chat.g.schema_id, "owner": "x"}, headers)
    assert unknown.status_code == 422
    session = chat.create(headers)
    assert chat.g.patch(f"/chat/sessions/{session['id']}", {"status": "deleted"}, headers).status_code == 422
    assert chat.g.patch(f"/chat/sessions/{session['id']}", {"title": "x" * 201}, headers).status_code == 422


def test_options_list_active_sources(chat: Chat) -> None:
    _, headers = chat.chatter()
    options = chat.g.ok(chat.g.get("/chat/options", headers))
    assert options["max_message_chars"] == 1000
    assert chat.g.schema_id in [s["id"] for s in options["sources"]]
