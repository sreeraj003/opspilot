"""Everyday business language: concepts worked out from the data, and replies to general messages (pure unit tests)."""

import json

import pytest
from pydantic import ValidationError

from app.ai.sql_generation.validators.sql_validator import PreliminarySQLValidator
from app.ai.understanding.schemas.intent import AggregationType, MetricRequest
from app.ai.understanding.schemas.llm_output import LLMInterpretation
from app.ai.understanding.services import general_messages
from app.ai.understanding.services.clarification import ClarificationEngine
from app.ai.understanding.services.schema_relevance import (
    KeywordSchemaRelevanceSelector,
)
from app.ai.understanding.validators.intent_validator import InterpretationValidator
from tests.sql_generation.helpers import context, make_intent, ref
from tests.understanding.helpers import (
    as_json,
    resolver,
    sales_permissions,
    sales_schema,
)

AVERAGE_ORDER = {
    "concept": "average order value", "business_term": None, "table": None, "column": None, "aggregation": None,
    "derived_from": ["sales.orders.total_amount", "sales.orders.id"],
    "definition": "Total order value divided by the number of orders",
}


def validate(question: str, *, infer: bool = True, **output: object):  # type: ignore[no-untyped-def]
    schema = sales_schema()
    parsed = LLMInterpretation.model_validate_json(as_json(**output))
    validator = InterpretationValidator(schema, sales_permissions(schema), [], resolver(), infer_meanings=infer)
    return parsed, validator.validate(question, parsed)


# --- concepts worked out from the data ---------------------------------------------------------------------


def test_an_everyday_concept_is_worked_out_from_registered_columns() -> None:
    parsed, validated = validate("whats our avg basket size", metrics=[AVERAGE_ORDER])

    assert not validated.issues and not validated.unmapped_concepts
    [metric] = validated.metrics
    assert metric.definition_source == "inferred" and metric.column is None
    assert [c.qualified for c in metric.source_columns] == ["sales.orders.total_amount", "sales.orders.id"]
    assert metric.definition == "Total order value divided by the number of orders"
    assert metric.aggregation == AggregationType.SUM
    # The calculation is stated plainly, and nothing needs clarifying.
    assert "Worked out average order value as total order value divided by the number of orders." in validated.assumptions
    assert not ClarificationEngine().evaluate(parsed, validated, []).requires_clarification
    # The columns it needs are authorized like any other field.
    assert validated.referenced == {"sales.orders": {"total_amount", "id"}}


def test_a_worked_out_concept_cannot_use_unknown_or_restricted_columns() -> None:
    _, unknown = validate("profit?", metrics=[{**AVERAGE_ORDER, "concept": "profit",
                                                "derived_from": ["sales.orders.unit_cost"]}])
    assert [i.code for i in unknown.issues] == ["unknown_column"] and not unknown.metrics

    _, restricted = validate("revenue per contact", metrics=[{**AVERAGE_ORDER, "concept": "revenue per contact",
                                                              "derived_from": ["sales.customers.email"]}])
    assert restricted.restricted and not restricted.metrics


def test_a_worked_out_concept_needs_a_plain_definition() -> None:
    _, validated = validate("avg basket", metrics=[{**AVERAGE_ORDER, "definition": None}])
    assert [i.code for i in validated.issues] == ["missing_definition"]


def test_strict_mode_does_not_work_out_concepts() -> None:
    parsed, validated = validate("whats our avg basket size", infer=False, metrics=[AVERAGE_ORDER])
    assert not validated.metrics and validated.unmapped_concepts == ["average order value"]
    result = ClarificationEngine(infer_meanings=False).evaluate(parsed, validated, [])
    assert result.requires_clarification


def test_sql_for_a_worked_out_concept_must_use_every_source_column() -> None:
    metric = MetricRequest(name="average order value", aggregation=AggregationType.SUM, definition_source="inferred",
                           definition="Total order value divided by the number of orders",
                           source_columns=[ref("sales.orders.total_amount"), ref("sales.orders.id")])
    ctx = context(make_intent(requested_metrics=[metric]))
    payload = ctx.payload()["business_intent"]["metrics"][0]
    assert payload["definition"] == "Total order value divided by the number of orders"
    assert payload["computed_from"] == ["sales.orders.total_amount", "sales.orders.id"]

    good = "SELECT SUM(o.total_amount) / COUNT(o.id) AS average_order_value FROM sales.orders AS o"
    assert PreliminarySQLValidator(ctx).validate(good).passed
    missing = PreliminarySQLValidator(ctx).validate("SELECT SUM(o.total_amount) AS average_order_value FROM sales.orders AS o")
    assert "metric_missing" in [i.code for i in missing.issues]


# --- general messages ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(("message", "kind"), [
    ("hi", "greeting"), ("Hello!", "greeting"), ("hey there", "greeting"), ("Good morning", "greeting"),
    ("hi, how are you?", "greeting"), ("thanks", "thanks"), ("Thank you so much!", "thanks"), ("great, thanks", "thanks"),
    ("bye", "farewell"), ("what can you do?", "help"), ("help", "help"), ("who are you", "help"),
    ("What data do you have?", "data_overview"), ("what information is available", "data_overview"),
    ("what can I ask?", "help"),
])
def test_obvious_general_messages_are_recognised(message: str, kind: str) -> None:
    assert general_messages.detect(message) == kind


@pytest.mark.parametrize("message", [
    "hi, what were sales last month?", "thanks, now show me by region", "show me profit", "how many customers do we have",
    "top 5 products", "what was revenue in march", "hello " * 30,
])
def test_data_questions_are_not_mistaken_for_general_messages(message: str) -> None:
    assert general_messages.detect(message) is None


def test_replies_describe_only_permitted_data_and_never_contain_figures() -> None:
    schema = sales_schema()
    permissions = sales_permissions(schema)
    for kind in ("greeting", "thanks", "farewell", "help", "data_overview", "off_topic", "other"):
        text = general_messages.reply(kind, schema, permissions, model_reply="Revenue was 42 million last year.")
        assert not any(ch.isdigit() for ch in text.replace("top 5", "")), text
        assert "payroll" not in text.lower() and "salar" not in text.lower()
    overview = general_messages.reply("data_overview", schema, permissions)
    assert "orders, customers and products" in overview
    assert "Who are our top 5 customers?" in overview
    friendly = general_messages.reply("other", schema, permissions, model_reply="Happy to help with that.")
    assert friendly.startswith("Happy to help with that.")


# --- finding the right tables for casual wording --------------------------------------------------------------


def test_casual_wording_still_finds_the_tables_that_answer_it() -> None:
    schema = sales_schema(extra_tables=12)
    permitted = [k for k in schema.tables if not k.startswith("hr.")]
    selector = KeywordSchemaRelevanceSelector()
    result = selector.select("how much money did we make from our clients", schema, candidates=permitted, max_tables=4)
    assert result.strategy == "keyword"
    assert {"sales.orders", "sales.customers"} <= set(result.tables)

    vague = selector.select("how are we doing?", schema, candidates=permitted, max_tables=4)
    assert vague.tables and "sales.orders" in vague.tables and "hr.payroll" not in vague.tables


# --- what the real model sends (nemotron, 2 Dec 2026) -----------------------------------------------------------

# "What were total sales last month?": the model names "Revenue" from the schema's descriptive glossary (no business
# term is registered) and writes null for an empty sorting list. Both used to end in "Didn't quite catch that".
REAL_TOTAL_SALES_REPLY = {
    "intent_type": "aggregation", "normalized_question": "What was the total sales amount last month?", "confidence": 0.95,
    "metrics": [{"concept": "total sales", "business_term": "Revenue", "table": "sales.orders", "column": "total_amount",
                 "aggregation": "sum", "derived_from": [], "definition": None}],
    "dimensions": [], "attributes": [],
    "filters": [{"table": "sales.orders", "column": "status", "operator": "in", "value": ["placed", "shipped", "delivered"],
                 "value_type": "string"}],
    "time": {"expression": "last month", "kind": "last_month", "quantity": None, "year": None, "month": None, "quarter": None,
             "start_date": None, "end_date": None, "date_table": "sales.orders", "date_column": "placed_at"},
    "comparison": None, "time_granularity": None, "sorting": None, "limit": None, "unmapped_concepts": [],
    "ambiguities": [], "assumptions": ["Total sales means Revenue as defined in the glossary."],
    "business_context": "", "clarification": {"needed": False, "missing_information": [], "question": None},
    "general_message": None,
}


def test_the_real_models_total_sales_reply_is_understood() -> None:
    parsed = LLMInterpretation.model_validate_json(json.dumps(REAL_TOTAL_SALES_REPLY))
    assert parsed.sorting == [] and parsed.business_context is None
    schema = sales_schema()
    validated = InterpretationValidator(schema, sales_permissions(schema), [], resolver()).validate(
        "What were total sales last month?", parsed)
    assert not validated.issues, validated.issues
    [metric] = validated.metrics
    assert metric.definition_source == "schema_column" and metric.column is not None
    assert metric.column.qualified == "sales.orders.total_amount" and metric.term_id is None
    assert not ClarificationEngine().evaluate(parsed, validated, []).requires_clarification


def test_strict_mode_still_refuses_an_unregistered_term() -> None:
    parsed = LLMInterpretation.model_validate_json(json.dumps(REAL_TOTAL_SALES_REPLY))
    schema = sales_schema()
    validated = InterpretationValidator(schema, sales_permissions(schema), [], resolver(), infer_meanings=False).validate(
        "What were total sales last month?", parsed)
    assert [i.code for i in validated.issues] == ["unknown_business_term"]


def test_only_empty_values_are_relaxed() -> None:
    with pytest.raises(ValidationError):
        LLMInterpretation.model_validate_json(json.dumps({**REAL_TOTAL_SALES_REPLY, "metrics": "revenue"}))
    with pytest.raises(ValidationError):
        LLMInterpretation.model_validate_json(json.dumps({**REAL_TOTAL_SALES_REPLY, "intent_type": None}))
    with pytest.raises(ValidationError):  # SQL is still refused wherever it appears
        LLMInterpretation.model_validate_json(json.dumps({**REAL_TOTAL_SALES_REPLY,
                                                          "business_context": "SELECT * FROM sales.orders"}))


def test_an_empty_time_object_means_no_period() -> None:
    # "how r we doing in each region": every time field null instead of "time": null.
    empty = {k: None for k in ("expression", "kind", "quantity", "year", "month", "quarter", "start_date", "end_date",
                               "date_table", "date_column")}
    parsed = LLMInterpretation.model_validate_json(json.dumps({**REAL_TOTAL_SALES_REPLY, "time": empty}))
    assert parsed.time is None
    # "which products made us the most profit this year": calendar_year without a year.
    this_year = {**empty, "expression": "this year", "kind": "calendar_year"}
    parsed = LLMInterpretation.model_validate_json(json.dumps({**REAL_TOTAL_SALES_REPLY, "time": this_year}))
    assert parsed.time is not None and parsed.time.kind.value == "this_year"
    # A real but broken time object is still refused.
    with pytest.raises(ValidationError):
        LLMInterpretation.model_validate_json(json.dumps({**REAL_TOTAL_SALES_REPLY,
                                                          "time": {**empty, "expression": "last month"}}))
