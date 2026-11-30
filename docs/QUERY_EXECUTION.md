# Query execution, result validation and data normalization (Module 12)

Module 12 runs a query that Module 11 approved, through Module 07's company GET API connector, then validates and
normalizes the answer and delivers it only to the user who may still see it. It adds no new way to send SQL: the only
input to execution is an **approval id**.

## 1. Generation, validation, approval, execution and delivery

| Stage | Module | What it means |
| --- | --- | --- |
| Generation | 10 | The LLM proposes SQL. It is untrusted text and cannot be executed. |
| Validation | 11 | The deterministic guard checks the stored SQL against the registry, permissions and rules. |
| Approval | 11 | A passing validation binds the exact rewritten SQL to a short-lived, single-use approval. |
| Execution | 12 | The approval is consumed and claimed once; the sealed request goes to the company GET API. |
| Delivery | 12 | Each time the result is read, the user's current permissions are checked again before rows are returned. |

A query that was executed is not necessarily delivered: if permissions, the schema or the connector change after
execution, the stored rows are withheld and deleted.

## 2. Architecture

```
app/ai/query_execution/
  policies/limits.py        ExecutionLimits from settings
  policies/failures.py      statuses, error categories, safe messages, mapping of guard and connector errors
  adapters/connector.py     ConnectorDispatcher: Module 07 ConnectorService.execute with tightened limits, exact numbers
  validators/response.py    structural checks: table shape, consistent keys, value kinds, sizes, nesting
  validators/projection.py  the approved SELECT list and LIMIT (SQLGlot) used to withhold extra columns
  normalizers/types.py      declared and inferred column types; exact value normalization
  normalizers/result.py     normalize_result: withhold, validate, normalize, truncate
  repositories/             records, metadata, payloads, events; advisory lock, stale sweep, expiry purge
  services/execution_service.py  QueryExecutionService (execute, result, metadata, history, export)
  schemas/result.py         API contracts
app/api/routes/query_execution.py
app/models/sql_execution.py
```

Reused, not duplicated: Module 11's `SQLExecutionGuard` (lock, re-validate, consume, seal), its validation pipeline
(for delivery re-checks) and SQLGlot helpers; Module 07's `ConnectorService`, HTTP client, destination policy,
credential handling and response adapters; Module 04's authorization engine; the audit and rate-limit helpers.

There is no direct database connection to any company database anywhere in OpsPilot.

## 3. Execution lifecycle

`POST /api/v1/ai/sql/approvals/{approval_id}/execute` (permission `ai.sql.execute`, rate limited) calls
`QueryExecutionService.execute_approved_query(approval_id, requesting_user_id)`:

1. **Load the approval.** Unknown or another user's approval: 404 and an audit event (no record, no hint).
2. **Start** (one short transaction): take a per-user PostgreSQL advisory lock, end stale executions of this user,
   purge expired result payloads, enforce `AI_SQL_EXEC_MAX_CONCURRENT_PER_USER` (429 with `Retry-After`) and create
   a `pending` execution record.
3. **Pre-check the connector.** An inactive connector rejects the execution without spending the approval.
4. **Authorize** with `SQLExecutionGuard`: lock the approval, check binding and expiry, re-run the whole Module 11
   pipeline against current state, consume it (`approved -> consumed`) and seal a `ValidatedQueryRequest`. Any guard
   refusal ends the record as `rejected` with a mapped category (expired, consumed, revoked, invalidated, SQL
   mismatch, permission changed, schema changed, ...).
5. **Mark running** and commit. No database transaction is open from here until the response is back.
6. **Dispatch** through `ConnectorService.execute`, which verifies the seal and SQL hash and claims the approval
   (`consumed -> executed`) before HTTPX. The request carries `X-OpsPilot-Execution-Id`.
7. **Validate and normalize** the response, store metadata and the payload, mark `succeeded`.
8. **Return** the result through the same delivery check as every later read.

Single use and concurrency: the guard's row lock plus the conditional consume/claim updates mean one approval sends
at most one query; a partial unique index allows only one dispatched execution per approval; two parallel requests
for the same approval produce one execution and one `approval_consumed` rejection (tested with `asyncio.gather`).

### Statuses

`pending`, `running`, `succeeded`, `failed`, `timed_out`, `outcome_unknown`, `rejected`, `cancelled`. A database
trigger freezes the identifying fields and allows only forward transitions (`pending -> running | rejected |
cancelled | failed`, `running -> succeeded | failed | timed_out | outcome_unknown | rejected`); finished executions
cannot change. Check constraints tie `error_category` to unsuccessful statuses, `completed_at` to terminal ones and
`started_at` to dispatched ones.

### Uncertain outcomes are never retried

The HTTP client records whether the request may have reached the company API (httpx trace events plus the
exception type). Connection failures before sending are certain (`failed`, `external_api_unavailable`). A read
timeout after sending is `timed_out`; a lost connection after sending, or an unexpected error during dispatch, is
`outcome_unknown`. Neither is retried automatically. The user sees "Outcome unknown" with the correlation id
(the execution id, also sent as `X-OpsPilot-Execution-Id`) to give to the company API team. Running it again needs a
new validation and approval.

An execution left `pending` or `running` longer than `AI_SQL_EXEC_MAX_DURATION_SECONDS + 60` (for example after a
process crash) is ended on the user's next execution: `pending -> cancelled`, `running -> outcome_unknown`.

## 4. Failure categories

`approval_not_found`, `approval_rejected`, `approval_expired`, `approval_consumed`, `approval_revoked`,
`approval_invalidated`, `sql_mismatch`, `permission_changed`, `schema_changed`, `connector_inactive`,
`connector_misconfigured`, `connector_auth_failed`, `destination_rejected`, `external_api_unavailable`,
`external_api_timeout`, `external_api_error`, `url_too_long`, `invalid_json`, `invalid_response_structure`,
`response_too_large`, `normalization_failed`, `outcome_unknown`, `concurrency_limit`, `internal_error`.

Each has a fixed safe message (`policies/failures.py`). Company API error text, URLs, headers, credentials and SQL are
never returned in error messages or written to the audit log.

## 5. Result validation

Before anything is stored, the response must be a valid JSON envelope (Module 07's response adapter, parsed with
`Decimal` for non-integers) whose rows are a list of objects with identical keys. Values may be null, booleans,
finite numbers, strings, or nested objects and arrays no deeper than `AI_SQL_EXEC_MAX_NESTING_DEPTH`; strings with
binary control characters are rejected. Column, cell length, row, response
and normalized-size limits are enforced. Any violation fails the execution with a category, never a partial guess.

**Withheld columns.** The approved SQL's projection (SQLGlot `named_selects`) is the only set of columns that may be
returned. A column the company API returns but the approved query did not select is removed and counted
(`withheld_columns_count`). If the projection cannot be determined, unexpected columns fail the result.

## 6. Normalization

| Source | Normalized as |
| --- | --- |
| Integer within ±(2^53 - 1) | JSON number |
| Larger integer | decimal string (no precision loss) |
| Non-integer number | exact decimal string from `Decimal`, never a float |
| Strict ISO date | `date` column, `YYYY-MM-DD` |
| ISO datetime with offset | converted to UTC, `...Z` |
| ISO datetime without offset | kept naive (not assumed to be UTC) |
| Other strings, booleans, null | unchanged |

Column types come from the envelope metadata when declared (binary types are refused) and are otherwise inferred from
all values of the column: integers only is `integer`, integers with decimals is `decimal`, strings become dates only
when every value is a strict ISO date, mixed kinds are `unknown`. Values are never fabricated or rounded.

The frontend formats numbers from these exact strings (digit grouping without converting to a float) and shows
datetimes in UTC.

## 7. Limits and truncation

| Setting | Default | Meaning |
| --- | --- | --- |
| `AI_SQL_EXEC_RATE_LIMIT_PER_USER` | 20 / min | execute requests per user |
| `AI_SQL_EXEC_MAX_CONCURRENT_PER_USER` | 2 | executions in flight per user |
| `AI_SQL_EXEC_MAX_DURATION_SECONDS` | 30 | total time for one dispatch (can only lower the connector's) |
| `AI_SQL_EXEC_MAX_RESPONSE_BYTES` | 5 MiB | response body (can only lower the connector's) |
| `AI_SQL_EXEC_MAX_ROWS` | 1000 | rows kept |
| `AI_SQL_EXEC_MAX_COLUMNS` | 100 | columns accepted |
| `AI_SQL_EXEC_MAX_CELL_LENGTH` | 10000 | characters per cell |
| `AI_SQL_EXEC_MAX_NESTING_DEPTH` | 5 | JSON nesting |
| `AI_SQL_EXEC_MAX_RESULT_BYTES` | 2 MiB | normalized result stored |
| `AI_SQL_EXEC_RESULT_RETENTION_MINUTES` | 60 | how long rows are kept |

Truncation is never hidden: when rows exceed the row or size limit the result keeps the first rows, sets
`truncated`, `rows_received` and `truncation_reasons`, and the UI shows "Partial result". Rows that were dropped are
still validated. When the approved query's own `LIMIT` was reached, `limit_reached` says more rows may exist.

## 8. Delivery, permissions and export

Every read of a result (`GET /executions/{id}`) re-runs the Module 11 evaluation for the original generation and
compares the permission fingerprint and query hash with the execution's. If anything changed, the rows are withheld,
the stored payload is deleted and a `result_withheld` event is written. Only the requesting user sees rows; users
with `ai.sql.execution.read_all` (auditors, admin only, not delegable) see a restricted view: status, timings and
counts, never rows or SQL. SQL is shown only when the user may view SQL. Expired payloads are reported as `expired`.

CSV export (`GET /executions/{id}/export`) needs `ai.sql.result.export` and the export decision of the current
permissions for every referenced column. Cells that could be spreadsheet formulas are prefixed with `'` (numeric
strings are left alone); truncation is announced in the `X-OpsPilot-Result-Truncated` header.

## 9. API (under `/api/v1/ai/sql`)

| Endpoint | Permission | Purpose |
| --- | --- | --- |
| `POST /approvals/{approval_id}/execute` | `ai.sql.execute` | Run an approval once; returns the execution result |
| `GET /executions` | `ai.sql.execute` | History: `offset`, `limit`, `status` (repeatable), `from`, `to`, `generation_id`, `scope=mine\|all` (`all` needs `ai.sql.execution.read_all`) |
| `GET /executions/{id}` | `ai.sql.execute` | Status, metadata and (if delivered) rows |
| `GET /executions/{id}/metadata` | `ai.sql.execute` | Columns, counts, truncation, withheld columns, correlation id |
| `GET /executions/{id}/export` | `ai.sql.result.export` | CSV of a delivered result |

The execute endpoint has no request body. There is still no endpoint that accepts SQL.

## 10. Persistence and audit

- `sql_execution_records`: one row per attempt (status, category, safe message, timings, sizes, hashes, ids).
- `sql_query_result_metadata`: columns, counts, truncation, withheld columns, limits.
- `sql_query_result_payloads`: the normalized rows and their expiry; deleted on expiry or withholding.
- `sql_execution_events`: append-only (trigger): `execution_requested`, `execution_rejected`,
  `execution_dispatched`, `execution_succeeded`, `execution_failed`, `execution_timed_out`,
  `execution_outcome_unknown`, `execution_cancelled`, `result_delivered`, `result_withheld`, `result_exported`,
  `columns_withheld`, `result_expired`. Events hold ids, hashes, counts and categories, never SQL, rows or secrets.

Migration `0010_create_query_execution_tables` creates the tables, the triggers and the partial unique index, inserts
`ai.sql.execute`, `ai.sql.execution.read_all` and `ai.sql.result.export`, grants them to Administrator and bumps the
authorization revision. `downgrade()` removes all of it.

## 11. Contract for the company API

OpsPilot sends one GET request per execution with the approved SQL and the header `X-OpsPilot-Execution-Id`. The
company backend remains responsible for its own safety and must:

- run the SQL with a **read-only** database account that has least privilege on only the registered objects;
- enforce a statement timeout and its own row and size limits;
- apply its own data authorization; OpsPilot's checks are an additional layer, not a replacement;
- log the execution id so outcome-unknown executions can be traced;
- answer with the documented JSON envelope (rows as objects, optional column metadata, optional execution time).

## 12. Deployment

Apply migrations (`alembic upgrade head`, automatic in Docker Compose), set the `AI_SQL_EXEC_*` values if the
defaults do not fit, and grant `ai.sql.execute` (and optionally `ai.sql.result.export`) to the roles that may run
queries. Rate limits and the stale sweep are per process; the concurrency limit is enforced in PostgreSQL and holds
across processes.

## 13. Known limitations

- Delivery re-runs the full guard, so a result is withheld if the connector is deactivated or the schema version
  changes after execution, even when the user's permissions did not change.
- There is no administrator action to resolve `outcome_unknown` executions; the path is the correlation id plus a new
  validation.
- An approval consumed by the guard is spent if the connector then turns out to be unavailable (it is never re-used).
- Results are held for a short retention period only; there is no long-term result storage.
- Rate limits are per process.
