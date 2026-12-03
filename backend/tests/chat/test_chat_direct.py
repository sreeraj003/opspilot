"""Chat's direct flow: question + conversation + permitted schema -> SQL model -> security guard -> answer."""

import json
from typing import Any

import pytest

from tests.ai.conftest import completion
from tests.answers.conftest import REGION_ROWS, good_reply
from tests.chat.conftest import QUESTION, Chat
from tests.query_execution.conftest import envelope
from tests.sql_generation.conftest import sql_reply

BRIEF_SQL = ('SELECT (SELECT SUM(o.total_amount) FROM sales.orders AS o) AS "total sales", '
             '(SELECT COUNT(o.id) FROM sales.orders AS o) AS "orders"')


@pytest.fixture
def direct(chat_factory: Any) -> Chat:
    return chat_factory(chat_direct_questions=True)


def sql_prompts(chat: Chat) -> list[str]:
    return [p for p in chat.prompts() if "SQL generation component" in p]


def test_a_question_goes_straight_to_sql_generation_with_the_permitted_schema(direct: Chat) -> None:
    _, headers = direct.chatter()
    session = direct.create(headers)
    direct.script(sql_reply(), completion(json.dumps(good_reply())))
    direct.reply(envelope(REGION_ROWS))

    reply = direct.ask(session["id"], QUESTION, headers)

    assert reply["status"] == "completed" and reply["message_type"] == "business_answer", reply
    prompts = direct.prompts()
    assert len(prompts) == 2  # SQL, then the answer: no separate understanding call
    payload = sql_prompts(direct)[0]
    assert '"intent_type":"open_question"' in payload and QUESTION in payload
    assert "sales.orders" in payload and "sales.customers" in payload
    assert '"email"' not in payload  # a column the user may not read is never offered
    assert len(direct.sql_requests()) == 1


def test_a_broad_request_becomes_one_row_of_headline_figures(direct: Chat) -> None:
    _, headers = direct.chatter()
    session = direct.create(headers)
    direct.script(sql_reply(BRIEF_SQL, referenced_tables=["sales.orders"],
                            referenced_columns=["sales.orders.total_amount", "sales.orders.id"], joins_used=[]),
                  completion(json.dumps(good_reply(direct_answer="Total sales are 185,000.50 across 42 orders.",
                                                   summary="Total sales are 185,000.50 across 42 orders.",
                                                   key_findings=[]))))
    direct.reply(envelope([{"total sales": 185000.5, "orders": 42}]))

    reply = direct.ask(session["id"], "get me a brief on everything", headers)

    assert reply["status"] == "completed", reply
    assert "couldn't find anything" not in reply["content"]
    assert len(direct.sql_requests()) == 1


def test_sql_the_user_may_not_run_is_still_rejected_by_the_guard(direct: Chat) -> None:
    _, headers = direct.chatter()
    session = direct.create(headers)
    # The model reaches for a column outside the user's permissions: generation and the guard refuse it.
    direct.script(*[sql_reply("SELECT c.email FROM sales.customers AS c WHERE c.region = 'Kerala' LIMIT 5",
                              referenced_columns=["sales.customers.email"])] * 4)
    reply = direct.ask(session["id"], "show customer emails", headers)
    assert reply["status"] == "failed", reply
    assert direct.sql_requests() == []


def test_a_follow_up_carries_the_conversation_to_sql_generation(direct: Chat) -> None:
    _, headers = direct.chatter()
    session = direct.create(headers)
    direct.script(sql_reply(), completion(json.dumps(good_reply())))
    direct.reply(envelope(REGION_ROWS))
    direct.ask(session["id"], QUESTION, headers)

    direct.script(sql_reply(), completion(json.dumps(good_reply())))
    direct.reply(envelope(REGION_ROWS))
    direct.ask(session["id"], "and only the top 2?", headers)

    payload = sql_prompts(direct)[-1]
    assert '"conversation"' in payload and QUESTION in payload


def test_a_greeting_gets_a_reply_without_any_query(direct: Chat) -> None:
    _, headers = direct.chatter()
    session = direct.create(headers)
    reply = direct.ask(session["id"], "hello", headers)
    assert reply["status"] == "completed" and direct.prompts() == [] and direct.sql_requests() == []


def test_sql_the_guard_would_reject_is_corrected_before_it_is_stored(direct: Chat) -> None:
    """A join to a derived "latest date" table, then too many subqueries: both go back to the model."""
    _, headers = direct.chatter()
    session = direct.create(headers)
    derived_join = ("SELECT SUM(o.total_amount) AS profit FROM sales.orders AS o JOIN "
                    "(SELECT MAX(x.placed_at) AS d FROM sales.orders AS x) AS m ON o.placed_at = m.d")
    too_many = "SELECT " + ", ".join(
        f'(SELECT COUNT(o{i}.id) FROM sales.orders AS o{i}) AS "n{i}"' for i in range(7))
    fixed = ("SELECT SUM(o.total_amount) AS profit FROM sales.orders AS o "
             "WHERE o.placed_at = (SELECT MAX(x.placed_at) FROM sales.orders AS x)")
    one_table = {"referenced_tables": ["sales.orders"], "referenced_columns": ["sales.orders.total_amount"],
                 "joins_used": []}
    direct.script(sql_reply(derived_join, **one_table), sql_reply(too_many, **one_table),
                  sql_reply(fixed, **one_table),
                  completion(json.dumps(good_reply(direct_answer="Profit on the last day was 1,200.",
                                                   summary="Profit on the last day was 1,200.", key_findings=[]))))
    direct.reply(envelope([{"profit": 1200}]))

    reply = direct.ask(session["id"], "how much was the last day profit", headers)

    assert reply["status"] == "completed", reply
    prompts = sql_prompts(direct)
    assert len(prompts) == 3
    assert "use a subquery in WHERE" in prompts[1]
    assert "too complex" in prompts[2]
    assert '"max_subqueries":6' in prompts[0]
    assert len(direct.sql_requests()) == 1
