"""Ask the chat real questions end to end, against this machine's database, AI provider and company API.

Developer tool for checking the conversational pipeline with the *real* model
(no canned replies). It starts the application in-process with the normal
settings (``.env``), acts as an existing user (by default the owner of the most
recent conversation, or ``--email``), and for each question:

1. calls the question-understanding preview and prints its status, explanation
   and validation issues, plus the model's raw reply (``--raw``) when it fails;
2. sends the question in a new conversation and waits for the reply, then prints
   its status, failure category and the text the user would see.

Nothing is printed about credentials. The model's raw reply can contain the
question and table names; it is only printed with ``--raw``.

Usage (from ``backend/``, with the same environment the backend uses)::

    python scripts/chat_smoke.py
    python scripts/chat_smoke.py --raw "What were total sales last month?"
"""

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if sys.platform == "win32":  # async psycopg cannot use Windows' default Proactor event loop
    import asyncio

    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.ai.services import llm_service as llm_module
from app.api.deps import get_current_principal
from app.core.config import get_settings
from app.main import create_app
from app.models.user import User
from app.services.auth_service import Principal

QUESTIONS = [
    "hi",
    "what data do you have?",
    "What were total sales last month?",
    "what was our profit last month?",
    "which products made us the most profit this year",
    "top 5 clients by sales",
    "how r we doing in each region",
    "whats the avg order value by channel",
    "can you book me a flight",
]

RAW: list[tuple[str, str]] = []


def _capture_raw_replies() -> None:
    original = llm_module.LLMService.generate

    async def generate(self: Any, *args: Any, **kwargs: Any) -> Any:
        response = await original(self, *args, **kwargs)
        RAW.append((str(kwargs.get("operation", "")), response.content))
        return response

    llm_module.LLMService.generate = generate  # type: ignore[method-assign]


def _pick_user(email: str | None) -> uuid.UUID:
    engine = create_engine(get_settings().database_url.get_secret_value())
    try:
        with engine.connect() as connection:
            if email:
                row = connection.execute(text("SELECT id FROM users WHERE lower(email) = :e"), {"e": email.lower()}).first()
            else:
                row = connection.execute(text(
                    "SELECT user_id FROM chat_sessions WHERE user_id IS NOT NULL ORDER BY created_at DESC LIMIT 1"
                )).first()
    finally:
        engine.dispose()
    if row is None:
        raise SystemExit("No matching user: pass --email of a user who can use chat.")
    return row[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("questions", nargs="*", help="questions to ask (default: the standard sample set)")
    parser.add_argument("--email", help="act as this user (default: owner of the most recent conversation)")
    parser.add_argument("--raw", action="store_true", help="print the model's raw replies for failed questions")
    parser.add_argument("--timeout", type=float, default=240.0, help="seconds to wait for each reply")
    args = parser.parse_args()
    questions = args.questions or QUESTIONS

    _capture_raw_replies()
    # No housekeeping sweep from this process: it must not touch the running app's conversations.
    app = create_app(get_settings().model_copy(update={"chat_sweep_interval_seconds": 0}))
    with TestClient(app) as client:
        database = app.state.database

        user_id = _pick_user(args.email)

        async def principal() -> Principal:
            async with database.session() as session:
                user = await session.get(User, user_id)
                assert user is not None
                session.expunge(user)
                return Principal(user=user, session_id=uuid.uuid4())

        app.dependency_overrides[get_current_principal] = principal
        api = "/api/v1"

        options = client.get(f"{api}/chat/options").json()
        if not options.get("sources"):
            print("No active data source for this user.")
            return 1
        source = options["sources"][0]
        source_id = source["id"]
        print(f"Data source: {source.get('name')}\n")

        failures = 0
        for question in questions:
            print("=" * 100)
            print(f"Q: {question}")
            RAW.clear()
            preview = client.post(f"{api}/ai/understand/preview", json={"question": question, "schema_source_id": source_id})
            body = preview.json()
            if preview.status_code != 200:
                print(f"  understanding: HTTP {preview.status_code} {json.dumps(body)[:300]}")
            else:
                print(f"  understanding: {body['status']} | {body['explanation']}")
                if body.get("intent"):
                    intent = body["intent"]
                    print(f"    metrics: {[(m['name'], m['definition_source'], m.get('definition')) for m in intent['requested_metrics']]}")
                    if intent.get("assumptions"):
                        print(f"    assumptions: {intent['assumptions']}")
                if body["clarification"]["requires_clarification"]:
                    print(f"    asks: {body['clarification']['clarification_question']}")
                for issue in body["validation"]["issues"]:
                    print(f"    issue: {issue['code']} {issue['location']} {issue['message']}")
                if args.raw and body["status"] == "rejected":
                    for operation, content in RAW:
                        print(f"    raw {operation} reply:\n{content[:4000]}")

            session = client.post(f"{api}/chat/sessions", json={"schema_source_id": source_id, "title": "Smoke test"}).json()
            sent = client.post(f"{api}/chat/sessions/{session['id']}/messages", json={"message": question}).json()
            message_id = sent["assistant_message"]["id"]
            deadline = time.monotonic() + args.timeout
            reply: dict[str, Any] = {}
            while time.monotonic() < deadline:
                reply = client.get(f"{api}/chat/messages/{message_id}").json()
                if reply.get("status") not in ("pending", "processing"):
                    break
                time.sleep(1.0)
            ok = reply.get("status") == "completed"
            failures += 0 if ok or reply.get("status") == "awaiting_clarification" else 1
            print(f"  chat: {reply.get('status')} ({reply.get('message_type')}, {reply.get('failure_category')})")
            print("  reply: " + str(reply.get("content", "")).replace("\n", "\n         "))
            client.delete(f"{api}/chat/sessions/{session['id']}")
        print("=" * 100)
        print(f"{len(questions) - failures} of {len(questions)} questions answered (or asked back)")
        return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
