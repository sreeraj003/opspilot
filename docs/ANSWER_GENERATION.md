# AI answer generation and business insights (Module 13)

Module 13 turns one successful, delivered query execution (Module 12) into a structured business answer. The answer
is grounded in the actual result: every number in it is read from the result or calculated by the backend with
`Decimal`, and every sentence the model writes is checked against the data before it is stored or shown.

Code: `backend/app/ai/answers/` (`schemas/`, `services/`, `prompts/`, `validators/`, `formatters/`, `insights/`);
tests in `backend/tests/answers/`; frontend in `frontend/src/features/answers/`.

## 1. Boundary and rules

- The only input is an **execution id**. The request model forbids every other field, so rows, values or SQL sent
  by a client are rejected with `422`; the backend always loads the stored result itself.
- The result is loaded through `QueryExecutionService.result()`, which re-runs the Module 11 authorization
  (permission fingerprint and query hash). A withheld, expired, restricted or failed result is never answered.
- The model never does trusted arithmetic, never validates itself and never sees SQL, credentials, connector details
  or columns withheld from the result.
- Causes, forecasts and statistical significance are never stated. Correlation is not presented as causation.
- Truncation, row limits, nulls, missing columns and incomplete comparisons are always disclosed.
- Answers reuse the Module 08 `LLMService` (one client, usage records, provider errors), the Module 09 business intent
  and business terms, and the Module 12 execution service. No new LLM client, execution path or permission engine.

## 2. Pipeline

```
execution_id
  │ 1. Authorize: ai.answer.generate + ai.sql.execute; the execution is the user's own
  │ 2. Load result via Module 12 (re-authorized delivery) + stored metadata
  │ 3. Integrity check: status succeeded, columns/row count/types/nullability match the stored metadata
  │ 4. Classify columns (measure, time, category, identifier, unsupported) using the intent
  │ 5. Sufficiency assessment and data limitations                       (validators/sufficiency.py)
  │ 6. Deterministic insights and fact registry F1..Fn                  (insights/engine.py + calculations.py)
  │ 7. Prompt: question, intent, columns, rows (bounded), facts, limitations, terms   (prompts/answer_prompt.py)
  │ 8. LLMService.generate (temperature 0, JSON object)                 (Module 08)
  │ 9. Strict parse (LLMAnswerOutput) → FactualClaimValidator           (validators/claims.py)
  │      rejected claims → one regeneration with feedback (AI_ANSWER_MAX_CORRECTIONS)
  │      still failing / provider error / malformed → backend-written answer from facts
  │10. Assemble BusinessAnswer, deterministic confidence, persist + audit event
  ▼
AnswerView
```

An empty result skips the model entirely and returns the fixed "no matching records" answer.

## 3. `BusinessAnswer`

All models forbid unknown fields. Numbers are exact decimal text (`"142000"`, `"13.60"`), never floats, and each has a
display string produced by the backend formatters. Text fields reject SQL, code and tool instructions.

| Field | Content |
| --- | --- |
| `answer_id`, `execution_id`, `original_question` | Identity and the question from the stored intent |
| `answer_status` | `answered`, `no_data` (empty result), `insufficient_data` (rows exist but nothing answers the question) |
| `direct_answer`, `summary` | Validated model text, or backend text when the model was not usable |
| `key_findings[]` | `title`, `explanation`, `finding_type`, `statement_type` (`observed` / `interpretation`), `supporting_value` and `supporting_display` (from a backend fact, never the model), `supporting_column`, `supporting_rows`, `fact_ids`, `verification` (`verified` / `corrected`), `source` (`model` / `backend`) |
| `metrics[]` | `name`, `value`, `display_value`, `unit`, `formatting_type`, `source_column`, `calculation` (`value`, `sum`, `average`, `minimum`, `maximum`, `count`), `label`, `supporting_rows` |
| `comparisons[]` | current/previous labels, values and displays, `absolute_change`, `percentage_change`, `percentage_change_status` (`ok`, `missing`, `undefined`), `direction` |
| `trends[]` | `direction` (`increasing`, `decreasing`, `stable`, `fluctuating`), `observations`, `supporting_data_points`, `notable_changes`, overall change |
| `rankings[]`, `distributions[]` | Top/bottom items with ties and completeness; shares of a complete additive total |
| `caveats[]`, `data_limitations[]` | Model caveats that passed validation; backend limitations with `code`, `message`, `severity` |
| `confidence` | Deterministic (section 6.4), never the model's self-assessment |
| `validation` | `status` (`verified`, `corrected`, `deterministic`), counts, `regenerated`, issue codes |
| `chart` | Optional suggestion (`line` / `bar`, `x_column`, `y_column`); charts themselves are drawn by Module 15 ([VISUALIZATION.md](VISUALIZATION.md)) |
| `formatting` | Company `locale`, `currency` (or null) and `timezone` used for display text |
| `row_count`, `truncated`, `generated_at`, `provider`, `model`, `prompt_version` | Context |

## 4. Sufficiency and limitations

`assess()` decides what the result can support before any text is written. Every message is fixed backend text.

| Code | When | Effect |
| --- | --- | --- |
| `empty_result` | No rows | Fixed answer: no matching records; **never read as zero**. No model call |
| `single_row` | One row for a ranking, trend or distribution question | Nothing ranked or followed over time |
| `truncated` | Result exceeded installation limits | Totals, rankings and shares cover the returned rows only; no totals or shares are calculated |
| `row_limit_reached` | The query's own LIMIT was hit | As above |
| `null_values` | A measure has nulls | Nulls are excluded and counted, never treated as zero |
| `missing_expected_columns` | A metric or dimension of the intent is absent | Confidence low; no statements about it |
| `incomplete_comparison` | A comparison was asked but fewer than two periods have values | No comparison calculated |
| `unsupported_data_types` | Nested or mixed values | Column not used for calculations |
| `no_numeric_columns` | No measure | No totals, comparisons or trends |
| `withheld_columns` | Module 12 removed unapproved columns | They are never sent to the model or mentioned |
| `partial_period` | The intent's period includes today | Values may still change |
| `duplicate_dimension_values` | Repeated category or period labels | No total, ranking or trend over them |
| `context_sampled` | More rows than `AI_ANSWER_MAX_CONTEXT_ROWS` | The model saw a sample; facts still use every delivered row |
| `model_unavailable` | Provider error or unusable output | The backend wrote the answer from the facts |

Before any of this, the integrity check compares the delivered result with its stored metadata (status, column set,
row count, row shape, value types and nullability). A mismatch is refused with `ANSWER_RESULT_INTEGRITY`.

## 5. Calculation rules

All calculations live in `services/calculations.py` and use `Decimal` with 60 significant digits.

- Inputs are `Decimal` or `None`. `None` (null or non-numeric) is **missing**, never zero; zero is a real value.
  Floats are converted through `repr`, booleans and NaN are missing.
- **Sum, average, minimum, maximum, count** skip missing values and report how many were skipped. With no value the
  result is `missing`.
- **Absolute difference** = current − previous (exact).
- **Percentage change** = (current − previous) / |previous| × 100. Dividing by the absolute previous value keeps the
  sign meaning up or down when the previous value is negative. Previous = 0 gives `undefined`, never a number.
- **Contribution (share)** = value / total × 100, only when every value is present and non-negative and the total is
  not zero.
- **Ratio** = a / b; b = 0 or missing gives `undefined`.
- **Period over period**: the latest period against the one before it, in period order.
- **Rounding**: sums, differences, minimum and maximum are exact. Averages and ratios are rounded to 4 decimal
  places and percentages to 2, both `ROUND_HALF_UP` (5 rounds away from zero). Display rounding happens only in the
  formatters (section 9).

## 6. Factual validation

`FactualClaimValidator` is independent of the model. It reads the model's JSON, splits each text field into
sentences and decides for each claim: keep, correct deterministically, or reject.

### 6.1 Checks

- **Numbers**: every number (locale-aware, with K/M/B, million, lakh and crore, and `%`) must match a result cell, a
  number inside a period or category label, a small count, or a backend fact value, within half a unit of the last
  digit written. Numbers after a currency code are never treated as counts.
- **Percentages** must match a percentage fact (or a value of a percentage-like column). A wrong percentage is
  replaced with the correct value when exactly one percentage fact can be meant (cited facts first, then facts for
  the column or category named in the sentence); otherwise the sentence is rejected.
- **Direction words** (increased, fell, stable, …) must match the direction of the facts the sentence is about.
- **Ranking words** (highest, lowest, top) must name the category the data ranks there.
- **References**: cited fact ids must exist (unknown ids are dropped), referenced columns must exist, metric names
  must match the intent, business terms or result columns, row references must exist.
- **Forbidden content**: causal explanations (because, due to, driven by, …), statistical significance or
  correlation claims, completeness claims (overall, across all, …) on an incomplete result, mentions of withheld
  columns, SQL or code. A caveat may use causal wording only to explain a data limitation.
- **Disclosure**: required limitations (empty, truncated, row limit, incomplete comparison) are always part of the
  answer's `data_limitations`, added by the backend.

### 6.2 Outcomes

- Rejected sentences are removed; a finding with a rejected claim is dropped.
- If anything was rejected or the direct answer is empty, the model is asked once more with the issue list as
  feedback (`AI_ANSWER_MAX_CORRECTIONS`, 0 or 1).
- If the second reply still fails, the backend writes the direct answer, summary and findings from the facts
  (`validation.status = deterministic`). Provider errors and malformed output take the same path.
- `supporting_value` and `supporting_display` of a finding come from its first cited fact, never from the model.

### 6.3 Validation status

`verified` (every claim matched), `corrected` (claims were corrected or removed), `deterministic` (backend text only).

### 6.4 Confidence

Low when the answer is not `answered`, an expected column is missing or a requested comparison is impossible. Medium
when the model was unavailable, the validation corrected something or a warning limitation applies. High otherwise.

## 7. Insight engine

`insights/engine.py` produces the fact registry (F1, F2, …), metrics, comparisons, trends, rankings, distributions,
backend findings and the chart suggestion, from every delivered row.

- **Trend**: at least 3 periods with values, in period order, with unique labels. *Stable* when every adjacent
  change is within ±2 %; *increasing* or *decreasing* when every adjacent change moves the same way (or not at all);
  otherwise *fluctuating*. A *notable change* is an adjacent change of at least 20 %; it is a size threshold, not a
  statistical test.
- **Comparison**: latest period against the previous one, or a single row's current/previous column pair.
- **Ranking**: top and bottom 3 among rows with a value; ties are flagged; on an incomplete result it says "among the
  returned rows".
- **Distribution**: shares of the total, only when the result is complete, every value is present and none is
  negative; includes the top-3 share.
- **Totals**: only for additive measures (sum, count or unspecified aggregation) of a complete result with unique
  dimension values; averages, minimum and maximum otherwise.
- **Chart**: a line for a measure over time, a bar for a measure by category, only with at least two plotted values.

## 8. Prompt and model call

The prompt is versioned (`PROMPT_VERSION = "answer-generation-v1"`, `prompts/answer_prompt.py`). The system message
requires one JSON object, forbids invented numbers, arithmetic, causes, forecasts and the word "significant", and
requires each finding to cite fact ids and every limitation to be stated. The user message is JSON with the question,
the intent, the columns, up to `AI_ANSWER_MAX_CONTEXT_ROWS` rows (cells cut to 200 characters), up to 80 facts, the
limitations, relevant business terms (at most 10) and the formatting conventions. Rows are dropped until the message
fits in 30,000 characters. SQL, connector details and withheld columns are never included.

The call goes through `LLMService.generate` with temperature 0, `response_format = json_object`,
`AI_ANSWER_MAX_OUTPUT_TOKENS` and operation `answer_generation`, so Module 08 records usage. Output longer than
20,000 characters or not matching `LLMAnswerOutput` is treated as malformed. Tests never call a live provider.

## 9. Formatting

`formatters/values.py` formats display text deterministically from the company's settings: application settings
`business.currency` and `business.locale`, then `BUSINESS_CURRENCY` / `BUSINESS_LOCALE`, and the business timezone.
**No currency is assumed**: with none configured, amounts are plain numbers. Locale tables cover grouping and decimal
separators (including Indian grouping for `en-IN`) and currency placement (`USD 1,234.50`, `1.234,50 EUR`); JPY-style
currencies use 0 decimal places. Datetimes are converted to the company timezone. Percentages are shown with a sign
for changes.

## 10. API

All endpoints are under `/api/v1`, authenticated, require **both** `ai.answer.generate` and `ai.sql.execute`, set
`Cache-Control: no-store` and are audited. Generate and regenerate are rate limited per user
(`AI_ANSWER_RATE_LIMIT_PER_USER` per minute).

| Method and path | Purpose |
| --- | --- |
| `POST /ai/answers/generate` | Body `{"execution_id": "…"}` only. Generates an answer for the user's own delivered execution |
| `GET /ai/answers/{answer_id}` | Reads a stored answer. Access is re-checked; if permissions changed, the answer is withheld |
| `GET /ai/executions/{execution_id}/answers` | The execution's answers (newest first, no answer text) and regenerations left |
| `POST /ai/answers/{answer_id}/regenerate` | A new answer from the same execution, within `AI_ANSWER_MAX_MANUAL_REGENERATIONS` |

Errors: `ANSWER_EXECUTION_NOT_FOUND` (404, also for other users' executions), `ANSWER_NOT_FOUND` (404),
`ANSWER_EXECUTION_NOT_SUCCEEDED`, `ANSWER_RESULT_UNAVAILABLE` (withheld or expired), `ANSWER_RESULT_INTEGRITY`,
`ANSWER_CONTEXT_UNAVAILABLE`, `ANSWER_REGENERATION_LIMIT` (all 409), 403 without permission, 422 for extra fields,
429 when rate limited.

## 11. Persistence, audit and observability

- `ai_answer_records` (immutable by trigger): the answer JSON, status, validation status and counts, confidence,
  result hash (SHA-256 of the delivered result), query hash, row count, truncation, provider, model, prompt version,
  attempts, latency, error category and request id. The prompt, the raw model reply, SQL and result rows are not
  stored.
- `ai_answer_events` (append-only by trigger): `answer_generated`, `answer_regenerated`, `answer_rejected`,
  `answer_withheld`, with ids, counts, issue codes, error category, latency, request id and the execution's
  correlation id. No answer text, values, SQL or prompts.
- Model usage is recorded by Module 08.

## 12. Configuration

| Setting | Default | Meaning |
| --- | --- | --- |
| `AI_ANSWER_RATE_LIMIT_PER_USER` | 10 | Generations and regenerations per user per minute |
| `AI_ANSWER_MAX_CORRECTIONS` | 1 | Extra model request after failed validation (0 or 1) |
| `AI_ANSWER_MAX_MANUAL_REGENERATIONS` | 3 | Manual regenerations per execution |
| `AI_ANSWER_MAX_OUTPUT_TOKENS` | 1500 | Output token ceiling (still capped by `AI_MAX_OUTPUT_TOKENS`) |
| `AI_ANSWER_MAX_CONTEXT_ROWS` | 50 | Rows sent to the model |
| `BUSINESS_CURRENCY` | empty | ISO 4217 code; empty means not configured |
| `BUSINESS_LOCALE` | `en-US` | BCP 47 locale |

## 13. Frontend

The execution result view shows a **Business answer** panel for the user's own delivered executions when they have
`ai.answer.generate` and `ai.sql.execute`. It loads the latest stored answer or offers **Generate answer**, shows a
loading state and server errors, and renders the direct answer, summary, confidence and validation badges, key
findings (with interpretation and corrected markers), metrics, comparisons, trends, rankings, distributions, caveats
and data limitations, with notices for empty and partial results. Charts of the
result are drawn by the Visualizations panel (Module 15, [VISUALIZATION.md](VISUALIZATION.md)). Actions: **Copy answer**,
**Regenerate** (with the count left), **View source query** (only when the server reports SQL visibility) and
**View results**. All numbers are the backend's display text; the browser does not calculate answer values.

## 14. Examples

### 14.1 Successful result

Result: `month, revenue` with 2026-08 118000, 2026-09 121500.50, 2026-10 125000.10, 2026-11 142000. USD, en-US.

Facts sent to the model (excerpt):

```
F2 absolute_change  Revenue increased from USD 125,000.10 (2026-10) to USD 142,000.00 (2026-11), a difference of USD 16,999.90.
F3 percentage_change The change in revenue from 2026-10 to 2026-11 is +13.6%.
F4 trend            Revenue is increasing over 2026-08 to 2026-11 (4 periods).
F6 percentage_change From 2026-08 to 2026-11, revenue changed by +20.3%.
F7 total            The total revenue across 4 rows is USD 506,500.60.
```

If the model writes "Revenue grew 15% in November because of the festive season", the validator corrects 15 % to
13.6 % (F3 is the only matching percentage) and rejects the causal clause, then asks once more. The stored answer
(abridged):

```json
{
  "answer_status": "answered",
  "direct_answer": "Revenue increased by 13.6% from 2026-10 to 2026-11.",
  "summary": "Revenue rose in each of the last three months, from USD 118,000.00 in 2026-08 to USD 142,000.00 in 2026-11.",
  "key_findings": [{"title": "Latest month up", "finding_type": "comparison", "fact_ids": ["F2", "F3"],
                    "supporting_value": "16999.90", "supporting_display": "USD 16,999.90", "verification": "verified"}],
  "metrics": [{"name": "Total revenue", "value": "506500.60", "display_value": "USD 506,500.60", "calculation": "sum"}],
  "trends": [{"direction": "increasing", "overall_percentage_change": "20.34"}],
  "data_limitations": [],
  "confidence": "high",
  "validation": {"status": "verified", "regenerated": true},
  "chart": {"chart_type": "line", "x_column": "month", "y_column": "revenue"}
}
```

### 14.2 Empty result

No model call. The answer:

```json
{
  "answer_status": "no_data",
  "direct_answer": "No matching records were returned for this question, so there is no value to report. This does not mean the value is zero: no data matched the question's filters.",
  "summary": "No matching records were returned for this question, so there is no value to report. This does not mean the value is zero: no data matched the question's filters.",
  "key_findings": [], "metrics": [], "chart": null,
  "data_limitations": [{"code": "empty_result", "severity": "warning",
    "message": "The query returned no matching records. This does not mean the value is zero; no data matched the question's filters."}],
  "confidence": "low",
  "validation": {"status": "deterministic"}
}
```

### 14.3 Truncated result

Result: `region, revenue`, Kerala 125000.5 and Tamil Nadu 42000, truncated (2 of 5000 rows). No total or shares are
calculated, rankings say "among the returned rows", and a claim such as "Kerala leads across all regions" is rejected
as a completeness claim.

```json
{
  "answer_status": "answered",
  "direct_answer": "Kerala has the highest revenue among the returned rows: USD 125,000.50.",
  "rankings": [{"dimension": "region", "complete": false}],
  "distributions": [],
  "data_limitations": [{"code": "truncated", "severity": "warning",
    "message": "The result is incomplete: only 2 of 5000 rows are available because the result exceeded this installation's limits. Totals, rankings and shares describe the available rows only."}],
  "confidence": "medium",
  "truncated": true
}
```

## 15. Known limitations

- Any change to the authorization revision changes the user's permission fingerprint (Module 12 behaviour), so stored
  answers are withheld after unrelated permission changes, such as creating another user.
- Answers need the result payload, which is kept only for Module 12's retention period.
- Number matching accepts values within half a unit of the precision written and small counts; a coincidental match
  with an unrelated cell value is possible.
- Currency and count columns are detected from column names and the intent; an unusual name is formatted as a plain
  number.
- The backend locale table covers common locales; others fall back to their language's conventions.
- Rate limits are per process.
- The raw model reply is not stored, so a rejected claim can be reviewed only by its issue code.
