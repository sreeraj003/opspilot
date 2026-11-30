"""Module 13: independent factual claim validation of model text."""

from app.ai.answers.validators.claims import IssueCode
from tests.answers.helpers import MONTHLY, check, intent, result

ROWS = [{"month": "2026-10", "revenue": "125000"}, {"month": "2026-11", "revenue": "142000"}]
REVENUE = result(MONTHLY, ROWS)
COMPARE = intent("comparison", comparison=True)


def codes(validated: object) -> list[tuple[str, str]]:
    return [(i.code, i.action) for i in validated.issues]  # type: ignore[attr-defined]


def test_correct_numerical_claim_is_verified() -> None:
    text = "Revenue increased from 125,000 in October to 142,000 in November, a rise of approximately 13.6%."
    validated = check(REVENUE, text, COMPARE)
    assert validated.direct_answer == text and validated.issues == []


def test_incorrect_percentage_is_corrected_deterministically() -> None:
    validated = check(REVENUE, "Revenue rose from 125,000 to 142,000, an increase of 25%.", COMPARE)
    assert validated.direct_answer == "Revenue rose from 125,000 to 142,000, an increase of 13.6%."
    assert (IssueCode.INCORRECT_PERCENTAGE, "corrected") in codes(validated)


def test_incorrect_percentage_is_rejected_when_the_fact_is_ambiguous() -> None:
    rows = [{"month": f"2026-0{i}", "revenue": v} for i, v in enumerate(["100", "130", "120", "180"], start=1)]
    validated = check(result(MONTHLY, rows), "Revenue moved by 99% in one month.", intent())
    assert validated.direct_answer == "" and (IssueCode.INCORRECT_PERCENTAGE, "rejected") in codes(validated)


def test_incorrect_numerical_claim_is_rejected() -> None:
    validated = check(REVENUE, "Revenue reached 150,000 in November. It was 125,000 in October.", COMPARE)
    assert validated.direct_answer == "It was 125,000 in October."
    assert (IssueCode.UNSUPPORTED_NUMBER, "rejected") in codes(validated)


def test_rounded_and_scaled_numbers_match_at_their_precision() -> None:
    assert check(REVENUE, "Revenue was about 142K in November and 0.125 million in October.", COMPARE).issues == []
    assert check(REVENUE, "Revenue changed by roughly 14%.", COMPARE).issues == []


def test_unsupported_metric_and_unknown_column() -> None:
    finding = {"title": "Profit", "explanation": "Profit was 142,000.", "finding_type": "metric", "metric": "profit"}
    validated = check(REVENUE, "Revenue was 142,000 in November.", COMPARE, findings=[finding])
    assert validated.findings == [] and (IssueCode.UNSUPPORTED_METRIC, "rejected") in codes(validated)
    finding = {"title": "Revenue", "explanation": "Revenue was 142,000.", "finding_type": "metric",
               "supporting_column": "margin"}
    validated = check(REVENUE, "Revenue was 142,000 in November.", COMPARE, findings=[finding])
    assert validated.findings == [] and (IssueCode.UNKNOWN_COLUMN, "rejected") in codes(validated)


def test_valid_finding_keeps_backend_supporting_value() -> None:
    finding = {"title": "Revenue grew", "explanation": "Revenue increased by 17,000 (13.6%).",
               "finding_type": "comparison", "fact_ids": ["F2", "F3", "F99"], "supporting_column": "revenue",
               "row_refs": [0, 1, 7]}
    validated = check(REVENUE, "Revenue increased in November.", COMPARE, findings=[finding])
    kept = validated.findings[0]
    assert kept.supporting_value == "17000" and kept.fact_ids == ["F2", "F3"] and kept.supporting_rows == [0, 1]
    assert kept.verification == "corrected"
    assert (IssueCode.UNKNOWN_FACT, "corrected") in codes(validated)
    assert (IssueCode.INVALID_ROW_REFERENCE, "corrected") in codes(validated)


def test_incorrect_trend_direction_is_rejected() -> None:
    validated = check(REVENUE, "Revenue declined in November.", COMPARE)
    assert validated.direct_answer == "" and (IssueCode.INCORRECT_TREND_DIRECTION, "rejected") in codes(validated)
    rows = [{"month": f"2026-0{i}", "revenue": v} for i, v in enumerate(["100", "110", "130"], start=1)]
    assert check(result(MONTHLY, rows), "Revenue was stable over the period.", intent()).direct_answer == ""
    assert check(result(MONTHLY, rows), "Revenue grew every month.", intent()).direct_answer


def test_unsupported_causal_claim_is_removed() -> None:
    validated = check(REVENUE, "Revenue increased in November. This was driven by the festival season.", COMPARE)
    assert validated.direct_answer == "Revenue increased in November."
    assert (IssueCode.UNSUPPORTED_CAUSAL_CLAIM, "rejected") in codes(validated)


def test_statistical_significance_claim_is_removed() -> None:
    validated = check(REVENUE, "Revenue increased in November. The increase is statistically significant.", COMPARE)
    assert validated.direct_answer == "Revenue increased in November."
    assert (IssueCode.UNSUPPORTED_SIGNIFICANCE, "rejected") in codes(validated)


def test_missing_limitation_disclosure_is_detected() -> None:
    truncated = result(MONTHLY, ROWS, truncated=True, rows_received=900)
    validated = check(truncated, "Revenue increased in November.", COMPARE)
    assert (IssueCode.MISSING_LIMITATION_DISCLOSURE, "added") in codes(validated)
    disclosed = check(truncated, "Revenue increased in November.", COMPARE,
                      caveats=["The result is incomplete because it was truncated."])
    assert disclosed.issues == []


def test_completeness_claims_are_rejected_on_incomplete_results() -> None:
    truncated = result(MONTHLY, ROWS, truncated=True, rows_received=900)
    validated = check(truncated, "Overall revenue increased in November.", COMPARE, caveats=["The result is incomplete."])
    assert (IssueCode.OVERSTATED_COMPLETENESS, "rejected") in codes(validated)


def test_ranking_claims_must_name_the_ranked_item() -> None:
    columns = [("region", "string"), ("revenue", "decimal")]
    rows = [{"region": "Kerala", "revenue": "900"}, {"region": "Goa", "revenue": "100"}]
    ranking = intent("ranking", dimensions=[{"name": "region", "column": {"table": "sales.customers", "column": "region"}}])
    assert check(result(columns, rows), "Goa has the highest revenue.", ranking).direct_answer == ""
    assert check(result(columns, rows), "Kerala has the highest revenue at 900.", ranking).issues == []


def test_withheld_columns_and_sql_never_appear() -> None:
    from tests.answers.helpers import output, validator

    v, _ = validator(REVENUE, COMPARE, withheld=["customer_email"])
    validated = v.validate(output("Revenue increased in November. The customer email list is long."))
    assert validated.direct_answer == "Revenue increased in November."
    assert (IssueCode.RESTRICTED_DATA_REFERENCE, "rejected") in codes(validated)
    validated = v.validate(output("Run SELECT revenue FROM sales.orders to check."))
    assert validated.direct_answer == "" and (IssueCode.EXECUTABLE_CONTENT, "rejected") in codes(validated)


def test_period_labels_and_counts_are_allowed_numbers() -> None:
    assert check(REVENUE, "The 2 months in the result are 2026-10 and 2026-11.", COMPARE).issues == []
    validated = check(REVENUE, "Revenue was USD 2 in November.", COMPARE)
    assert (IssueCode.UNSUPPORTED_NUMBER, "rejected") in codes(validated)


def test_caveats_may_explain_data_limitations_but_not_business_causes() -> None:
    truncated = result(MONTHLY, ROWS, truncated=True, rows_received=900)
    validated = check(truncated, "Revenue increased in November.", COMPARE,
                      caveats=["Totals are partial because the result was truncated.",
                               "Sales rose because of a marketing campaign."])
    assert validated.caveats == ["Totals are partial because the result was truncated."]
