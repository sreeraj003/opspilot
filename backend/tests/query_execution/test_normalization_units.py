"""Module 12 unit tests (no database): response validation, type normalisation, projection, limits, failure mapping."""

import asyncio
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.ai.query_execution.normalizers.result import normalize_result
from app.ai.query_execution.normalizers.types import infer_type
from app.ai.query_execution.policies.failures import (
    ExecutionErrorCategory as C,
    ExecutionStatus as S,
    from_connector_error,
    from_guard_reason,
)
from app.ai.query_execution.policies.limits import ExecutionLimits
from app.ai.query_execution.validators.projection import approved_projection
from app.ai.query_execution.validators.response import ResultValidationError
from app.connectors.adapters.http_client import ConnectorHttpClient, Timeouts
from app.connectors.adapters.response import ResponseContract, normalize, parse_json
from app.connectors.errors import ConnectorExecutionError, ErrorCategory
from app.connectors.security.destinations import DestinationPolicy

LIMITS = ExecutionLimits()


def run(rows: list[dict[str, Any]], metadata: dict[str, Any] | None = None, limits: ExecutionLimits = LIMITS,
        sql: str | None = None) -> Any:
    projection = approved_projection(sql, "postgres") if sql else None
    return normalize_result(rows, metadata=metadata, limits=limits, projection=projection)


def parsed(text: str) -> list[dict[str, Any]]:
    result = normalize(parse_json(text.encode(), precise=True), ResponseContract(), http_status=200, size=len(text))
    return result.rows


# --- response validation ----------------------------------------------------------------------------


def test_valid_envelope_normalises_to_the_documented_shape() -> None:
    rows = parsed('{"success": true, "data": [{"month": "2026-10", "revenue": 125000}, '
                  '{"month": "2026-11", "revenue": 142000}], "metadata": {"execution_time_ms": 45}}')
    table = run(rows)
    assert [(c.name, c.data_type) for c in table.columns] == [("month", "string"), ("revenue", "integer")]
    assert table.rows == [{"month": "2026-10", "revenue": 125000}, {"month": "2026-11", "revenue": 142000}]
    assert table.row_count == 2 and table.truncated is False


def test_empty_result() -> None:
    table = run([])
    assert table.columns == [] and table.rows == [] and table.row_count == 0 and not table.truncated


def test_malformed_json_is_invalid_json() -> None:
    with pytest.raises(ConnectorExecutionError) as error:
        parse_json(b'{"success": true, "data": [', precise=True)
    assert from_connector_error(error.value) == (S.FAILED, C.INVALID_JSON)
    with pytest.raises(ConnectorExecutionError):
        parse_json(b'{"success": true, "data": [{"x": NaN}]}', precise=True)


def test_missing_data_and_bad_rows_are_structure_errors() -> None:
    for body in ('{"success": true}', '{"success": true, "data": {"x": 1}}', '{"success": true, "data": [1, 2]}'):
        with pytest.raises(ConnectorExecutionError) as error:
            normalize(parse_json(body.encode(), precise=True), ResponseContract(), http_status=200, size=1)
        assert from_connector_error(error.value) == (S.FAILED, C.INVALID_RESPONSE_STRUCTURE)


def test_inconsistent_row_structure_is_rejected() -> None:
    with pytest.raises(ResultValidationError) as error:
        run([{"a": 1, "b": 2}, {"a": 1, "c": 2}])
    assert error.value.category == C.INVALID_RESPONSE_STRUCTURE


def test_metadata_must_match_the_returned_columns() -> None:
    with pytest.raises(ResultValidationError):
        run([{"a": 1}], {"columns": [{"name": "b", "type": "int"}]})
    with pytest.raises(ResultValidationError):
        run([{"a": 1}], {"columns": "a"})


# --- types ------------------------------------------------------------------------------------------


def test_nulls_are_kept_and_never_filled() -> None:
    table = run([{"a": None, "b": 1}, {"a": None, "b": None}])
    assert table.rows == [{"a": None, "b": 1}, {"a": None, "b": None}]
    assert [(c.data_type, c.nullable) for c in table.columns] == [("null", True), ("integer", True)]


def test_decimals_keep_their_exact_text() -> None:
    rows = parsed('{"success": true, "data": [{"amount": 0.10}, {"amount": 12345678901234567890.123456789}, {"amount": 3}]}')
    table = run(rows)
    assert table.columns[0].data_type == "decimal"
    assert [r["amount"] for r in table.rows] == ["0.10", "12345678901234567890.123456789", "3"]


def test_large_integers_are_not_rounded() -> None:
    rows = parsed('{"success": true, "data": [{"id": 9007199254740993}, {"id": 1}]}')
    table = run(rows)
    assert table.columns[0].data_type == "integer"
    assert [r["id"] for r in table.rows] == ["9007199254740993", 1]


def test_dates_and_datetimes() -> None:
    table = run([{"d": "2026-10-01", "t": "2026-10-01T10:00:00+05:30", "n": "2026-10-01 08:00:00"},
                 {"d": None, "t": "2026-10-02T00:00:00Z", "n": "2026-10-02 09:30:00.5"}])
    types = {c.name: (c.data_type, c.timezone) for c in table.columns}
    assert types == {"d": ("date", None), "t": ("datetime", "utc"), "n": ("datetime", "naive")}
    assert table.rows[0]["t"] == "2026-10-01T04:30:00Z" and table.rows[1]["n"] == "2026-10-02T09:30:00.500000"


def test_ambiguous_strings_are_not_reinterpreted() -> None:
    assert infer_type(["2026-10", "2026-11"]).data_type == "string"
    assert infer_type(["12345"]).data_type == "string"
    assert infer_type(["2026-10-01", "not a date"]).data_type == "string"
    assert infer_type([1, "a"]).data_type == "unknown"
    assert infer_type([True, False]).data_type == "boolean"
    assert infer_type([{"a": 1}]).data_type == "json"


def test_declared_types_must_be_respected() -> None:
    table = run([{"amount": "10.50", "id": "123"}],
                {"columns": [{"name": "amount", "type": "numeric(12,2)"}, {"name": "id", "type": "bigint"}]})
    assert table.rows == [{"amount": "10.50", "id": 123}]
    with pytest.raises(ResultValidationError) as error:
        run([{"flag": "yes"}], {"columns": [{"name": "flag", "type": "boolean"}]})
    assert error.value.category == C.NORMALIZATION_FAILED
    with pytest.raises(ResultValidationError):
        run([{"blob": "abc"}], {"columns": [{"name": "blob", "type": "bytea"}]})


def test_binary_values_are_rejected() -> None:
    with pytest.raises(ResultValidationError) as error:
        run([{"a": "bin\x00ary"}])
    assert error.value.category == C.NORMALIZATION_FAILED


def test_float_declared_columns_are_numbers() -> None:
    table = run([{"ratio": Decimal("0.25")}], {"columns": [{"name": "ratio", "type": "double precision"}]})
    assert table.rows == [{"ratio": 0.25}]


# --- limits -----------------------------------------------------------------------------------------


def test_row_limit_truncates_explicitly() -> None:
    table = run([{"a": i} for i in range(10)], limits=ExecutionLimits(max_rows=3))
    assert table.row_count == 3 and table.rows_received == 10 and table.truncated
    assert table.truncation_reasons == ["row_limit"]


def test_result_size_limit_truncates_explicitly() -> None:
    table = run([{"a": "x" * 500} for _ in range(10)], limits=ExecutionLimits(max_result_bytes=1200))
    assert 0 < table.row_count < 10 and table.truncation_reasons == ["size_limit"]


def test_column_cell_and_depth_limits_reject() -> None:
    with pytest.raises(ResultValidationError) as error:
        run([{f"c{i}": i for i in range(5)}], limits=ExecutionLimits(max_columns=4))
    assert error.value.category == C.RESPONSE_TOO_LARGE
    with pytest.raises(ResultValidationError) as error:
        run([{"a": "x" * 50}], limits=ExecutionLimits(max_cell_length=16))
    assert error.value.category == C.RESPONSE_TOO_LARGE
    with pytest.raises(ResultValidationError) as error:
        run([{"a": {"b": {"c": [1]}}}], limits=ExecutionLimits(max_nesting_depth=2))
    assert error.value.category == C.INVALID_RESPONSE_STRUCTURE


def test_malformed_rows_beyond_the_truncation_point_still_reject() -> None:
    with pytest.raises(ResultValidationError):
        run([{"a": 1}, {"a": 2}, {"a": "x\x00"}], limits=ExecutionLimits(max_rows=1))


# --- projection -------------------------------------------------------------------------------------


def test_unselected_columns_are_withheld() -> None:
    sql = "SELECT c.region, SUM(o.total) AS revenue FROM s.o AS o JOIN s.c AS c ON o.c = c.id GROUP BY c.region LIMIT 5"
    table = run([{"region": "A", "REVENUE": 1, "email": "x@y"}], sql=sql)
    assert [c.name for c in table.columns] == ["region", "REVENUE"] and table.withheld_columns == ["email"]
    assert table.rows == [{"region": "A", "REVENUE": 1}] and table.query_row_limit == 5


def test_unnamed_expressions_allow_database_chosen_names() -> None:
    projection = approved_projection("SELECT COUNT(*) FROM s.o", "postgres")
    assert projection is not None and projection.unnamed == 1
    assert projection.split(["count"]) == (["count"], [])
    assert projection.split(["count", "secret"])[1] == ["count", "secret"]


# --- failure mapping --------------------------------------------------------------------------------


@pytest.mark.parametrize(("reason", "category"), [
    ("approval_expired", C.APPROVAL_EXPIRED), ("approval_executed", C.APPROVAL_CONSUMED),
    ("approval_consumed", C.APPROVAL_CONSUMED), ("replay", C.APPROVAL_CONSUMED),
    ("approval_revoked", C.APPROVAL_REVOKED), ("different_user", C.APPROVAL_NOT_FOUND),
    ("sql_modified", C.SQL_MISMATCH), ("permissions_changed", C.PERMISSION_CHANGED),
    ("schema_version_changed", C.SCHEMA_CHANGED), ("revalidation_validation_failed:schema_changed", C.SCHEMA_CHANGED),
    ("revalidation_rejected:permission_denied", C.PERMISSION_CHANGED),
    ("revalidation_validation_failed:connector_unavailable", C.CONNECTOR_INACTIVE),
    ("revalidation_rejected:unsafe_function", C.APPROVAL_INVALIDATED), ("revalidation_unavailable", C.APPROVAL_REJECTED),
])
def test_guard_reasons_map_to_public_categories(reason: str, category: C) -> None:
    assert from_guard_reason(reason) == category


def test_uncertain_connector_failures_are_never_reported_as_failed() -> None:
    assert from_connector_error(ConnectorExecutionError(ErrorCategory.TIMEOUT, "t", outcome_uncertain=True)) == (
        S.TIMED_OUT, C.EXTERNAL_API_TIMEOUT)
    assert from_connector_error(ConnectorExecutionError(ErrorCategory.CONNECTION_FAILED, "x", outcome_uncertain=True)) == (
        S.OUTCOME_UNKNOWN, C.OUTCOME_UNKNOWN)
    assert from_connector_error(ConnectorExecutionError(ErrorCategory.TIMEOUT, "t")) == (S.FAILED, C.EXTERNAL_API_TIMEOUT)


# --- dispatch tracking in the shared HTTP client ------------------------------------------------------


class _Resolver:
    async def __call__(self, host: str, port: int) -> list[str]:
        return ["93.184.216.34"]


def _client(handler: Any) -> ConnectorHttpClient:
    policy = DestinationPolicy(allowed_hosts=["api.example.com"], resolver=_Resolver())
    return ConnectorHttpClient(policy, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(("exc", "uncertain"), [
    (httpx.ConnectError("refused"), False), (httpx.ConnectTimeout("slow"), False),
    (httpx.ReadTimeout("slow"), True), (httpx.RemoteProtocolError("lost"), True), (httpx.ReadError("reset"), True),
])
def test_http_client_reports_whether_the_request_may_have_been_sent(exc: Exception, uncertain: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    async def go() -> ConnectorExecutionError:
        client = _client(handler)
        try:
            await client.get("https://api.example.com/sql", params=[("sql", "SELECT 1")], headers={},
                             timeouts=Timeouts(1, 1, 2), max_bytes=1000)
        except ConnectorExecutionError as error:
            return error
        finally:
            await client.aclose()
        raise AssertionError("no error")

    assert asyncio.run(go()).outcome_uncertain is uncertain
