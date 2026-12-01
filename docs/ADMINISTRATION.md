# Administration: installation settings, audit log and usage monitoring (Module 17)

This guide covers the settings administrators change at run time, the audit log explorer, retention and usage
monitoring: what each does, who may use it, the API, and the limits. The design is in ARCHITECTURE.md section 17.

## 1. Permissions

| Permission | Delegable | Grants |
| --- | --- | --- |
| `settings:read` (Module 03) | yes | Read installation settings (never secrets) |
| `settings:manage` (Module 03) | no | Change settings, store or remove AI API keys, test AI settings |
| `audit.read` (new) | yes | Search and open audit records, see retention status |
| `audit.manage` (new) | no | Remove expired audit and usage records now |
| `usage.read` (new) | yes | Usage summaries, time series, connector and system health |

The administrator role holds all of them (migration 0014). Every endpoint checks its permission on the server; the
navigation only hides what a person cannot use. Two existing rules still apply on top:

- Actor names and email addresses in audit records are shown only to viewers who also hold `users:read`; others see
  the actor's id.
- SQL security records (Module 11) show their metadata only to viewers who also hold `ai.sql.security.audit`; others
  see the record without metadata (`metadata_restricted: true`).

## 2. Installation settings

Settings are stored in the database (`application_settings`, keys `installation.<section>`), validated with Pydantic and
the field rules below on every write, and applied on top of the environment configuration for every request.

**Environment values are ceilings.** A limit marked "ceiling" can be lowered below the environment's value, never
raised above it. A security switch marked "disable only" can be turned off, but not on when the environment turns it
off. A stored value that is no longer allowed (for example after the environment value was lowered) is ignored, logged
as a warning and flagged in the API as `ignored_override`; the environment value applies instead.

| Section | Fields |
| --- | --- |
| `general` | installation name (shown in the application footer and `/health`), timezone, locale, currency (the Module 09/13 `business.*` settings) |
| `ai` | active provider, NVIDIA model, OpenAI-compatible model and base URL, temperature, most output tokens, request timeout (ceiling), retries (ceiling) |
| `query_limits` | 16 ceilings: generated SQL row limit; guard row, time, SQL length, join and table limits; approval lifetime; execution row, time, response size, stored result size and concurrency limits; per-person rate limits for executions, SQL generation, questions and answers |
| `retention` | audit retention (90 to 3650 days, empty keeps forever), AI usage record retention (30 to 3650 days, empty keeps forever), query result retention (ceiling), conversation retention (1 to 3650 days, empty keeps conversations until their owner deletes them), export file retention (shared with the Module 16 export settings) |
| `security` | failed sign-ins before lockout, idle session lifetime, longest session, reset link lifetime (all ceilings), administrator reset links (disable only), record permission denials |

**Conversation retention** (Module 14): the conversation sweep removes conversations whose last activity is older
than the period, and conversations their owner deleted at its next run. Messages go with their conversation; the
query results, answers and charts they point to follow their own retention. See
[CONVERSATIONS.md](CONVERSATIONS.md#retention-module-17). The API's `unavailable` list is now empty.

**Export settings** (formats, row, size and time limits, PDF rows, background threshold, retention, cleanup) are the
Module 16 `exports.config` setting. They now live on the **Exports** tab of Installation settings; the Export history
page links there. The API is unchanged (`GET`/`PUT /exports/config`, `POST /exports/cleanup`).

**Connectors** are summarized read-only (counts, last test results, encryption, network rules from the environment);
connectors themselves are managed on the Connectors page (Module 07).

### AI API keys

- Keys are write-only: `PUT /admin/settings/ai/credentials/{provider}` stores one, `DELETE` removes it. No response,
  log line or audit record contains a key, not even partly. The settings view says only where the key in use comes
  from (`database` or `environment`).
- Stored keys are encrypted with the Module 07 `CredentialCipher` (AES-256-GCM with `CONNECTOR_ENCRYPTION_KEY`, its
  own associated data per key) in `installation_secrets`. Without an encryption key, keys cannot be stored.
- A stored key takes precedence over the environment key.
- **The environment's OpenAI-compatible key is never sent to a base URL entered in settings.** When the base URL is
  changed, a key must be stored for it; until then the provider has no key.
- Base URLs must use `https` (plain `http` is allowed outside production, for local model servers) and may not carry
  credentials, a query string or a fragment.

### Validate and test before saving

- `POST /admin/settings/{section}/validate` returns `valid`, the `problems` per field and the `changes` that saving
  would make, without saving.
- `POST /admin/settings/ai/test` sends one short request to the provider using the saved settings with the given
  unsaved values on top. Nothing is saved; the test is audited (`ai_provider_tested`) like the Module 08 test. It is
  rate limited with the Module 08 test limit (`AI_TEST_RATE_LIMIT_PER_USER`).

### Applying changes

Saved settings apply to new requests within 5 seconds in every backend process (each process caches the settings for
5 seconds; the process that saved them applies them at once). If the database cannot be read, the last known
settings, or the environment values, keep applying.

## 3. Audit log

The explorer reads, without copying, the append-only audit tables of every module:

| Source | Table | Module |
| --- | --- | --- |
| `authentication` | `auth_events` | 02: sign-in, sessions, passwords, user management |
| `access` | `authorization_audit_events` | 03: roles, permissions, data permissions, assignments |
| `schema` | `schema_audit_events` | 06 |
| `connector` | `connector_audit_events` | 07 |
| `question_understanding` | `ai_question_audit_events` | 09 |
| `sql_generation` | `ai_sql_generation_events` | 10 |
| `sql_security` | `sql_security_events` | 11: validation, approval, rejections |
| `query_execution` | `sql_execution_events` | 12: execution, results |
| `answers` | `ai_answer_events` | 13 |
| `visualizations` | `ai_visualization_events` | 15 |
| `exports` | `export_events` | 16: exports and downloads |
| `administration` | `admin_audit_events` (new) | 17: settings, keys (set/cleared, never the value), tests, retention runs, permission denials |

Each record shows the actor, action, resource, time, outcome (`success`, `failure` or `denied`) and request id; the
detail view adds the record's stored fields as metadata.

**Redaction.** Metadata is redacted when it is written (administration records) and again whenever it is shown:
credential-like keys (`password`, `secret`, `token`, `api_key`, `authorization`, `cookie`, `ciphertext`...) and content
keys (`sql`, `rows`, `question`, `prompt`, `answer`...) become `[REDACTED]`; string literals and numbers in SQL text
become `?`; bearer tokens and `sk-`/`nvapi-` style keys are removed from free text; strings, lists and nesting are
bounded.

**Search.** Filters: date range (default the last 7 days, at most 366 days, the end at most a day ahead), source,
category, action, actor, outcome, resource type and resource id. Results are newest first, 1 to 100 per page, with an
offset of at most 10,000; the total is counted up to 10,000 (`total_is_lower_bound` says when there are more). Each
source branch is filtered, ordered and limited on its own indexes before the union.

**Immutability.** No API changes or deletes a record (`PUT`, `PATCH` and `DELETE` answer 405). The database enforces
it too: every audit table has a trigger that refuses `DELETE` unless the retention job is running, and `UPDATE` except
setting a reference to null (needed when a referenced user or object is deleted).

**Permission denials.** When someone is refused an administrative endpoint, a `permission_denied` record is written
(actor, permission, path; never the request body), at most one per person, permission and minute. The `security`
setting `record_permission_denials` turns this off.

## 4. Retention

`audit_retention_days` applies to all twelve audit tables; `usage_retention_days` to `ai_usage_records`. Empty means
keep forever (the default). Removal runs every `AUDIT_RETENTION_INTERVAL_SECONDS` (default 21600, 0 disables it) and on
demand (`POST /admin/audit/retention/apply`, `audit.manage`). Each run deletes in batches of 5,000, at most 50,000 rows
per table (`complete: false` means run again), and is itself audited (`audit_retention_applied` with the counts).

## 5. Usage monitoring

All figures are computed from persisted records over a bounded date range (default 7 days, at most 366; hourly series
at most 14 days). Nothing is estimated:

- **AI**: requests, successes, failures, success rate, average and 95th percentile latency (`ai_usage_records`).
  Token totals count only what providers reported; when no request in the range reported tokens they are `null`,
  not `0`, and `token_coverage` says what share of requests reported them. A total is computed from reported input
  and output tokens when the provider did not send one. **Cost is always unavailable** (providers do not report
  prices).
- **Queries**: executions by status, success rate (among executions sent to the company API that finished), average
  and 95th percentile duration, rows returned (`sql_execution_records`).
- **Connectors**: configured, active, last test results, calls, failures, refusals, failure rate, average duration
  (`external_api_connectors`, `connector_audit_events`), and the same per connector.
- **Exports**: requested, completed, failed, cancelled, expired, revoked, in progress, downloads, by format.
- **Users**: active users (distinct people who signed in, asked, ran, generated or exported something), sign-ins,
  failed sign-ins, accounts.
- **Errors**: failed AI requests, executions, connector calls, exports and sign-ins.

Rates and averages are `null` when there is nothing to measure. Time series zero-fill counts for empty buckets; for
averages and tokens an empty bucket is `null` (a gap in the chart). Buckets use the requested IANA timezone, or the
company timezone.

**System health** reports the database, the AI provider configuration, connectors (degraded when any active connector
failed its last test), credential encryption and the export worker, plus the 20 most recent failures and denials
(source, action, outcome, time and record id only; actors and metadata need `audit.read`). It sends no request to the
AI provider or company APIs.

## 6. API (under `/api/v1`)

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /admin/settings` | `settings:read` | Every section, provider and key status, connector summary, unavailable settings |
| `GET /admin/settings/{section}` | `settings:read` | One section |
| `POST /admin/settings/{section}/validate` | `settings:manage` | Check values without saving |
| `PUT /admin/settings/{section}` | `settings:manage` | Save changed fields (`null` removes an override) |
| `PUT /admin/settings/ai/credentials/{provider}` | `settings:manage` | Store an API key (204) |
| `DELETE /admin/settings/ai/credentials/{provider}` | `settings:manage` | Remove the stored key (204) |
| `POST /admin/settings/ai/test` | `settings:manage` | Test saved or unsaved AI settings |
| `GET /installation/profile` | authenticated | Installation name, timezone, locale, currency |
| `GET /admin/audit/facets` | `audit.read` | Sources, actions, outcomes, range limits |
| `GET /admin/audit/records` | `audit.read` | Search (see section 3) |
| `GET /admin/audit/records/{source}:{id}` | `audit.read` | One record with redacted metadata |
| `GET /admin/audit/retention` | `audit.read` | Retention periods, expired counts, last run |
| `POST /admin/audit/retention/apply` | `audit.manage` | Remove expired records now |
| `GET /admin/usage/summary` | `usage.read` | Totals for a range |
| `GET /admin/usage/timeseries?metric=` | `usage.read` | One metric per hour or day |
| `GET /admin/usage/connectors` | `usage.read` | Connector health and call statistics |
| `GET /admin/usage/health` | `usage.read` | System health and recent errors |

Errors use the standard format. Invalid settings answer 422 `VALIDATION_ERROR` with `details` listing
`{field, message}`; a bad date range answers 422 `INVALID_DATE_RANGE`. Audit and usage responses are sent with
`Cache-Control: no-store`, like the AI settings test.

Example: lower the execution row limit and check it first.

```http
POST /api/v1/admin/settings/query_limits/validate
{"values": {"exec_max_rows": 500}}

200 {"valid": true, "problems": [], "changes": [{"field": "exec_max_rows", "old": 1000, "new": 500}]}

PUT /api/v1/admin/settings/query_limits
{"values": {"exec_max_rows": 500}}
```

## 7. Frontend

Administration navigation gains **Settings** (`/admin/settings`, tabs General, AI provider, Query limits, Retention,
Security, Exports, Connectors), **Audit log** (`/admin/audit`, filters, pagination, detail dialog, retention),
**Usage** (`/admin/usage`, range, summary tiles, Recharts time series, AI by model, connector health) and **System
health** (`/admin/health`). Values that were not measured are shown as "Not reported" or "Not measured", never as 0.

## 8. Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `AUDIT_RETENTION_INTERVAL_SECONDS` | `21600` | Seconds between automatic retention runs (0 disables them) |

The retention periods themselves are settings (section 2), empty by default.

## 9. Known limitations

- Settings are cached for up to 5 seconds per backend process, so other processes apply a change within 5 seconds.
- The access token lifetime and the network rules for connectors stay environment-only.
- The retention job and the export worker run in the API process; with several processes each runs its own (removal
  is idempotent).
- Usage and audit ranges are bounded (366 days; hourly series 14 days); there is no export of audit records.
- Cost cannot be reported: no provider in use reports prices.
- The conversation sweep runs in the API process (`CHAT_SWEEP_INTERVAL_SECONDS`); with several processes each runs it
  (removal is idempotent).
