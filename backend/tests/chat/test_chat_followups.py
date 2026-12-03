"""Follow-up questions: limited, permission-filtered context; every turn validated and executed anew (Module 14)."""

import json
from typing import Any

import pytest

from app.conversations.context.follow_up import classify_follow_up
from tests.chat.conftest import QUESTION, Chat
from tests.query_execution.conftest import envelope
from tests.understanding.conftest import metric

# The follow-up's interpretation (Module 10's SQL reply in these tests is the regional ranking query).
TOP_THREE = {
    "intent_type": "ranking",
    "normalized_question": "Which three regions have the highest revenue, in order?",
    "metrics": [metric("revenue", table="sales.orders", column="total_amount", aggregation="sum")],
    "dimensions": [{"concept": "region", "business_term": None, "table": "sales.customers", "column": "region",
                    "time_granularity": None}],
    "sorting": [{"target": "revenue", "direction": "desc"}],
    "limit": 5,
}


def conversation_section(prompt: str) -> dict[str, Any] | None:
    """The ``conversation`` object Module 09 put in the user payload, if any."""
    start = prompt.find("{")
    while start >= 0:
        try:
            payload = json.loads(prompt[start:])
        except json.JSONDecodeError:
            start = prompt.find("{", start + 1)
            continue
        return payload.get("conversation") if isinstance(payload, dict) else None
    return None


def understanding_prompts(chat: Chat) -> list[str]:
    return [p for p in chat.prompts() if "SQL generation component" not in p
            and "business data explanation assistant" not in p]


@pytest.mark.parametrize(("message", "expected"), [
    ("What about Goa?", True),
    ("And only the top three of them?", True),
    ("Show the same for last month", True),
    ("Compare it with last year", True),
    ("Only for them", True),
    ("Which customers placed the most orders in 2026 across every region?", False),
    ("Which region had the most?", True),
    ("Break that by region", True),
    ("How does that compare to October?", True),
    ("Which customer was the biggest contributor?", True),
    ("Why is Kerala so low?", True),
    ("Can you show this as a monthly trend?", True),
    ("Show the second one", True),
    ("What is the total revenue by region this year?", False),
    ("List customers that ordered electronics this month", False),
    ("How many orders did we get in November?", False),
])
def test_follow_up_detection(message: str, expected: bool) -> None:
    assert classify_follow_up(message, has_previous_turn=True).is_follow_up is expected
    assert classify_follow_up(message, has_previous_turn=False).is_follow_up is False


def test_a_follow_up_gets_the_earlier_turn_and_a_new_approval(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    first = chat.ask(session["id"], QUESTION, headers)
    chat.happy_path(interpretation=TOP_THREE)
    second = chat.ask(session["id"], "And only the top three of them?", headers)
    assert second["status"] == "completed" and second["follow_up"] is True, second

    prompt = understanding_prompts(chat)[-1]
    context = conversation_section(prompt)
    assert context is not None and context["previous_turns"], prompt
    earlier = json.dumps(context)
    assert "revenue" in earlier and QUESTION in earlier
    # Earlier answers and result values are never part of the context.
    assert "125,000.50" not in prompt and "Kerala has the highest" not in prompt
    assert "sk_live_secret_value_999" not in prompt

    # A new intent, generation, validation, approval and execution: nothing of the first turn is reused.
    assert second["execution_id"] != first["execution_id"]
    approvals = chat.g.approvals()
    assert len(approvals) == 2 and approvals[0].id != approvals[1].id
    assert len(chat.sql_requests()) == 2
    first_artifacts, second_artifacts = chat.artifacts(first["id"], headers), chat.artifacts(second["id"], headers)
    for kind in ("business_intent", "sql_generation", "security_validation", "query_execution"):
        assert first_artifacts[kind]["reference_id"] != second_artifacts[kind]["reference_id"], kind
    # The first approval is spent; replaying it through Module 12 is refused.
    replay = chat.g.post(f"/ai/sql/approvals/{approvals[0].id}/execute", None, headers)
    assert replay.json()["status"] == "rejected"


def test_a_standalone_question_gets_the_context_marked_probably_new(chat: Chat) -> None:
    """No follow-up wording: the model still sees the conversation, told it is probably a new question."""
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    chat.happy_path(interpretation=TOP_THREE)
    reply = chat.ask(session["id"], "Which regions had the highest total revenue across all orders in 2026?",
                     headers)
    assert reply["follow_up"] is False and reply["status"] == "completed", reply
    context = conversation_section(understanding_prompts(chat)[-1])
    assert context is not None and context["current_message"] == "probably_new_question"


def test_the_model_marks_an_unforeseen_follow_up(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    chat.happy_path(interpretation={**TOP_THREE, "uses_conversation": True})
    reply = chat.ask(session["id"], "Give me the three strongest of the regions across all orders ever placed",
                     headers)
    assert reply["status"] == "completed" and reply["follow_up"] is True, reply


def test_an_unrelated_question_after_an_hour_gets_no_context(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    chat.clock.advance(minutes=61)
    chat.happy_path(interpretation=TOP_THREE)
    reply = chat.ask(session["id"], "Which regions had the highest total revenue across all orders in 2026?",
                     headers)
    assert reply["follow_up"] is False
    assert conversation_section(understanding_prompts(chat)[-1]) is None
    # A follow-up worded as one still gets it (within the configured age).
    chat.happy_path(interpretation=TOP_THREE)
    chat.ask(session["id"], "And only the top three of them?", headers)
    assert conversation_section(understanding_prompts(chat)[-1]) is not None


OCTOBER = {"expression": "October 2026", "kind": "calendar_month", "quantity": None, "year": 2026, "month": 10,
           "quarter": None, "start_date": None, "end_date": None, "date_table": "sales.orders",
           "date_column": "placed_at"}
OCTOBER_RANKING_SQL = (
    "SELECT c.region, SUM(o.total_amount) AS revenue FROM sales.orders AS o "
    "JOIN sales.customers AS c ON o.customer_id = c.id WHERE c.region = 'Kerala' "
    "AND o.placed_at >= TIMESTAMPTZ '2026-10-01T00:00:00+00:00' AND o.placed_at < TIMESTAMPTZ '2026-11-01T00:00:00+00:00' "
    "GROUP BY c.region ORDER BY revenue DESC LIMIT 5"
)


def test_a_follow_up_keeps_the_earlier_period(chat: Chat) -> None:
    """"Only the top three of them" after a question about October: the period is copied from the earlier turn."""
    from tests.answers.conftest import REGION_ROWS, good_reply
    from tests.sql_generation.conftest import RANKING_INTERPRETATION, sql_reply
    from tests.understanding.conftest import completion, llm_reply

    _, headers = chat.chatter()
    session = chat.create(headers)
    first_intent = {**RANKING_INTERPRETATION, "time": OCTOBER,
                    "normalized_question": "Which regions had the highest revenue in October 2026?"}
    chat.script(llm_reply(**first_intent), sql_reply(OCTOBER_RANKING_SQL), completion(json.dumps(good_reply())))
    chat.reply(envelope(REGION_ROWS))
    first = chat.ask(session["id"], "Which regions had the highest revenue in October 2026?", headers)
    assert first["status"] == "completed", first

    chat.script(llm_reply(**{**TOP_THREE, "time": OCTOBER, "uses_conversation": True,
                             "normalized_question": "Which three regions had the highest revenue in October 2026?"}),
                sql_reply(OCTOBER_RANKING_SQL), completion(json.dumps(good_reply())))
    chat.reply(envelope(REGION_ROWS))
    second = chat.ask(session["id"], "Only the top three", headers)
    assert second["interpreted_question"] == "Which three regions had the highest revenue in October 2026?", second
    assert second["follow_up"] is True
    # Accepted at once: the model was not asked to correct the carried-over period.
    assert not any("time expression must be copied" in p for p in understanding_prompts(chat))


def test_the_latest_answer_names_are_context_but_never_its_figures(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    chat.happy_path(interpretation=TOP_THREE)
    chat.ask(session["id"], "What about the second one?", headers)
    prompt = understanding_prompts(chat)[-1]
    context = conversation_section(prompt)
    assert context is not None and context["previous_turns"][-1]["answer_ranked"][:2] == ["Kerala", "Goa"], context
    assert "125,000.50" not in prompt and "125000.5" not in prompt


def test_older_turns_are_summarised_in_one_line_each(chat_factory: Any) -> None:
    chat = chat_factory(chat_context_max_turns=1)
    _, headers = chat.chatter()
    session = chat.create(headers)
    for question in (QUESTION, "And only the top three of them?", "What about Goa?"):
        chat.happy_path(interpretation=TOP_THREE if "three" in question else None)
        chat.ask(session["id"], question, headers)
    context = conversation_section(understanding_prompts(chat)[-1])
    assert context is not None
    assert len(context["previous_turns"]) == 1 and "interpretation" in context["previous_turns"][0]
    # The older turn: its standalone wording only, no interpretation.
    assert context["earlier_questions"] == ["Which regions have the highest revenue?"]


def test_the_first_question_of_a_conversation_has_no_context(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    reply = chat.ask(session["id"], "What about revenue by region?", headers)
    assert reply["follow_up"] is False and reply["status"] == "completed", reply
    assert conversation_section(understanding_prompts(chat)[-1]) is None


def test_context_is_limited_to_the_configured_turns(chat_factory: Any) -> None:
    chat = chat_factory(chat_context_max_turns=1)
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    chat.happy_path(interpretation=TOP_THREE)
    chat.ask(session["id"], "And only the top three of them?", headers)
    chat.happy_path()
    chat.ask(session["id"], "What about Goa?", headers)
    context = conversation_section(understanding_prompts(chat)[-1])
    assert context is not None and len(context["previous_turns"]) == 1
    assert "three" in json.dumps(context["previous_turns"]).lower()


def test_old_turns_age_out_of_the_context(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    chat.clock.advance(minutes=24 * 60 + 1)
    chat.happy_path()
    reply = chat.ask(session["id"], "What about revenue by region?", headers)
    assert conversation_section(understanding_prompts(chat)[-1]) is None
    assert reply["status"] == "completed"


def test_failed_turns_are_not_used_as_context(chat: Chat) -> None:
    from tests.sql_generation.conftest import RANKING_INTERPRETATION, sql_reply
    from tests.understanding.conftest import llm_reply

    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.script(llm_reply(**RANKING_INTERPRETATION), sql_reply("DELETE FROM sales.orders"))
    chat.ask(session["id"], QUESTION, headers)
    chat.happy_path()
    chat.ask(session["id"], "What about Goa?", headers)
    assert conversation_section(understanding_prompts(chat)[-1]) is None


def test_context_drops_fields_the_user_may_no_longer_query(chat: Chat) -> None:
    _, headers = chat.chatter()
    session = chat.create(headers)
    chat.happy_path()
    chat.ask(session["id"], QUESTION, headers)
    # The data permission no longer covers the earlier turn's measure.
    narrowed = {"allowed_tables": ["customers"], "allowed_columns": ["customers.id", "customers.name",
                                                                      "customers.region"],
                "allowed_operations": ["aggregate", "read"], "row_filters": [], "allow_export": False,
                "allow_sql_view": True, "version": 1, "effect": "allow"}
    chat.g.api.sql("UPDATE permissions SET policy_definition = CAST(:p AS jsonb) WHERE key LIKE 'sales.view.%'",
                   p=json.dumps(narrowed))
    chat.g.api.sql("UPDATE authorization_state SET revision = revision + 1")
    chat.happy_path()
    chat.ask(session["id"], "What about Goa?", headers)
    prompt = understanding_prompts(chat)[-1]
    context = conversation_section(prompt)
    assert context is None or "total_amount" not in json.dumps(context)
