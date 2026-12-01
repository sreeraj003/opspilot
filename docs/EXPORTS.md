# Data export and report generation (Module 16)

Module 16 turns content a user may already see into files: query results as CSV, Excel or PDF, business answers as
PDF, charts as PDF or PNG, and combined reports (question, answer, key metrics, charts and the result table) as PDF.

## Principles

- **Only persisted, re-authorized content.** A request names *what* to export by id (an execution, an answer, a saved
  visualization) and a format. The server loads the content itself: the result through Module 12
  (`QueryExecutionService.result`, which re-runs the Module 11 evaluation, checks integrity and refuses withheld,
  failed or expired results), the stored Module 13 answer, and Module 15 configurations re-validated against the
  current result. Requests cannot carry SQL, rows, chart data, file names or paths: unknown fields are rejected.
- **Never invent data.** Values are written exactly as delivered. A missing value is an empty cell (CSV, Excel) or an
  em dash explained in the document (PDF), never zero. Partial results say so in every format.
- **Export is its own permission.** Seeing a result is not enough: creating an export needs `ai.sql.execute` and
  `ai.sql.result.export`, plus the data permission's export flag (`allow_export`) for every table and column the
  result uses. Answers also need `ai.answer.generate`, charts `ai.visualization.use`. No new permission was added.
- **Checked again at download.** Every download re-checks the permissions and the Module 12 delivery decision. If
  access changed after generation, the file is deleted and the export is marked `revoked`.
- **Private to the requester.** Users see, download and cancel only their own exports; anyone else's export (and
  anyone else's execution, answer or chart) is "not found", including for administrators.
- **No values in logs or audit.** Audit events and logs hold ids, formats, counts, sizes, hashes and error codes only.

## Formats

| Content (`source_type`) | Formats | Contents |
| --- | --- | --- |
| `query_result` | `csv`, `xlsx`, `pdf` | The delivered columns and rows |
| `answer` | `pdf` | The answer: summary, key findings, metrics, comparisons, rankings, caveats, limitations |
| `visualization` | `pdf`, `png` | A saved chart (`visualization_id`) or a recommended chart (`execution_id`, optional `chart_type`) |
| `report` | `pdf` | Question, answer (latest or `answer_id`), charts (recommended, or up to 6 `visualization_ids`) and table; each section can be turned off with `report` options |

- **CSV**: UTF-8, CRLF, one header row, exact delivered text (decimals as exact text, ISO dates). Text that a
  spreadsheet would run as a formula is prefixed with `'` (the Module 12 rule).
- **Excel**: a `Result` sheet with bold, frozen, filterable headers and typed cells (numbers, dates, date-times in the
  company timezone, booleans, text) with number formats from the company currency and locale; an `About` sheet with
  the question, generation time, notices and conventions. Numbers with more than 15 significant digits (more than
  Excel can hold exactly) are written as text so no digit is lost, and the About sheet says so.
- **PDF**: A4 (landscape for wide tables), a context table (question, generated at, by, query run, execution,
  result size, locale, currency, timezone), notices, answer sections, charts, and the result table with repeated
  headers and "Page X of Y". At most `EXPORT_PDF_MAX_TABLE_ROWS` rows are printed; the document says how many were
  left out and points to CSV or Excel. Fonts are DejaVu (shipped with Matplotlib), embedded.
- **PNG**: the chart drawn server-side with Matplotlib from the same configuration and rows, in the chart palette.
  A table view cannot be a PNG.

Charts in exports are the saved configuration or the server's recommended chart; local, unsaved changes in the
browser (filters, sort, hidden series) are not exported.

## Lifecycle

```
POST /exports
  1. Permissions (export, view, answer/chart as needed); refusals audited as export_denied
  2. Format supported for the content and enabled by the administrator
  3. Content belongs to the user (404 otherwise); rate limit and in-progress limit
  4. Load the content (Module 12 result re-authorized, data export flag, integrity; Module 13 / 15 records)
  5. Row limit (EXPORT_MAX_ROWS)
  6. Small exports are generated now (201); larger ones (more rows than the background threshold) are queued (202)
  7. Generation runs in a worker thread with a time limit and a file size limit; the file is written atomically
     under an unpredictable 256-bit key with mode 600, and its SHA-256 is recorded
GET /exports/{id}/download
  8. Owner only; status must be completed and not expired; permissions and delivery re-checked (revoked → file
     deleted, 403); file size and SHA-256 verified; sent as an attachment with no-store, nosniff and a sandbox CSP
Cleanup (every EXPORT_CLEANUP_INTERVAL_SECONDS, and POST /exports/cleanup)
  9. Expired files deleted, jobs marked expired; jobs interrupted by a restart failed; orphan files removed
```

Statuses: `pending`, `running`, `completed`, `failed`, `cancelled`, `expired`, `revoked`. Pending and running exports
can be cancelled; a background job re-checks permissions before it starts and stops if it was cancelled.

## API (under `/api/v1/exports`)

| Endpoint | Permission | Purpose |
| --- | --- | --- |
| `POST /exports` | authenticated (checked inside, audited) | Create an export (201 done, 202 queued) |
| `GET /exports` | `ai.sql.result.export` | Your export history (`offset`, `limit`, `status`, `source_type`, `format`) |
| `GET /exports/options` | authenticated | What you can export, retention and limits (for the UI) |
| `GET /exports/{id}` | `ai.sql.result.export` | One of your exports |
| `GET /exports/{id}/status` | `ai.sql.result.export` | Status only (for polling) |
| `POST /exports/{id}/cancel` | `ai.sql.result.export` | Cancel a pending or running export |
| `GET /exports/{id}/download` | authenticated (checked inside, audited) | Download the file |
| `GET /exports/config` | `settings:read` | Limits and retention, defaults, whether customized |
| `PUT /exports/config` | `settings:manage` | Change limits and retention (audited) |
| `POST /exports/cleanup` | `settings:manage` | Run cleanup now |

Example:

```http
POST /api/v1/exports
{"source_type": "report", "format": "pdf", "execution_id": "…",
 "report": {"include_answer": true, "include_charts": true, "include_table": false}}
```

Errors use the standard envelope. Codes: `EXPORT_PERMISSION_DENIED`, `EXPORT_DATA_NOT_PERMITTED` and
`EXPORT_ACCESS_REVOKED` (403); `EXPORT_SOURCE_NOT_FOUND`, `EXPORT_NOT_FOUND` (404); `EXPORT_SOURCE_UNAVAILABLE`,
`EXPORT_RESULT_EXPIRED`, `EXPORT_SOURCE_WITHHELD`, `EXPORT_SOURCE_INTEGRITY`, `EXPORT_NOT_READY`,
`EXPORT_NOT_CANCELLABLE` (409); `EXPORT_EXPIRED`, `EXPORT_FILE_UNAVAILABLE` (410); `EXPORT_FORMAT_NOT_SUPPORTED`,
`EXPORT_FORMAT_DISABLED`, `EXPORT_TOO_MANY_ROWS` (422); `EXPORT_ACTIVE_LIMIT` and the rate limit (429);
`EXPORT_STORAGE_UNAVAILABLE` (503). A failed job records `EXPORT_FILE_TOO_LARGE`, `EXPORT_GENERATION_TIMEOUT`,
`EXPORT_VALUE_TOO_LONG`, `EXPORT_CHART_EMPTY`, `EXPORT_LAYOUT_FAILED`, `EXPORT_INTERRUPTED` or
`EXPORT_INTERNAL_ERROR`.

## Configuration

Environment (`.env.example`, `docker-compose.yml`):

| Setting | Default | Meaning |
| --- | --- | --- |
| `EXPORT_STORAGE_DIR` | system temp `opspilot-exports` (Docker: `/app/exports` volume) | Where files are kept; must be shared by all backend processes |
| `EXPORT_RETENTION_HOURS` | 24 | Files are deleted after this |
| `EXPORT_MAX_ROWS` | 100000 | Larger results are refused |
| `EXPORT_MAX_FILE_BYTES` | 52428800 | Generation fails above this size |
| `EXPORT_MAX_GENERATION_SECONDS` | 60 | Generation fails after this |
| `EXPORT_PDF_MAX_TABLE_ROWS` | 500 | Rows printed in a PDF table |
| `EXPORT_BACKGROUND_THRESHOLD_ROWS` | 2000 | Larger exports run in the background |
| `EXPORT_MAX_ACTIVE_PER_USER` | 3 | Pending or running exports per user |
| `EXPORT_RATE_LIMIT_PER_USER` | 20 | New exports per user per minute |
| `EXPORT_CLEANUP_INTERVAL_SECONDS` | 300 | Cleanup interval; 0 turns the background loop off |

Administrators can override the enabled formats, retention, row, size, time, PDF and background limits at run time
(`PUT /exports/config`, stored as the application setting `exports.config`); the in-progress and rate limits stay
environment-only.

## Data model

- `export_jobs`: owner, content type and ids, format, options, status, processing mode, error code and message,
  file key, name, content type, size and SHA-256, row and column counts, truncation, query hash, request id,
  timestamps, expiry and download count. No rows, SQL or paths. A trigger keeps the owner and content references
  fixed; a file key exists only for completed jobs.
- `export_events`: append-only audit of `export_requested`, `export_generated`, `export_failed`, `export_denied`,
  `export_downloaded`, `download_denied`, `export_cancelled`, `export_expired`, `export_revoked`,
  `export_file_deleted` and `config_updated`, with ids, formats, counts and reasons only.

## Frontend

- **Export** menus on the query result (CSV, Excel, PDF, full report), on an answer (answer PDF, report with this
  answer) and on each chart (PDF, PNG). Only formats the server offers to the user are listed (`GET /exports/options`);
  the menus are hidden without the export permission or the data export flag. Small exports download at once; large
  ones show their progress with a cancel button and download when ready.
- **Export history** (`/admin/exports`): your exports with status, size, expiry, download and cancel, filters and
  pagination; expired, revoked and failed exports say why. Since Module 17 the export settings are on the
  **Exports** tab of Installation settings (`/admin/settings?tab=exports`): `settings:read` sees them,
  `settings:manage` can change them and run cleanup. Export history links there.

## Known limitations

- Background exports run as tasks inside the API process. A restart ends running jobs (they are marked
  `EXPORT_INTERRUPTED` by cleanup). Several backend processes must share `EXPORT_STORAGE_DIR`.
- Revocation follows Module 12: a change to the downloading user's own data permissions for the exported query
  (columns, row filters, deny rules, expiry) withholds the result, so exports generated before it are revoked at
  download. Unrelated permission changes elsewhere in the installation do not (fixed in Module 19).
- The embedded DejaVu fonts cover Latin, Greek and Cyrillic; other scripts (for example CJK or Devanagari) may not
  render in PDFs or PNGs.
- PDF tables are capped at `EXPORT_PDF_MAX_TABLE_ROWS` rows; use CSV or Excel for full data.
- Exports can only be made while the Module 12 result payload is retained (`AI_SQL_EXEC_RESULT_RETENTION_MINUTES`).
- The Module 12 endpoint `GET /ai/sql/executions/{id}/export` (CSV) remains for API compatibility; the UI uses
  Module 16.
