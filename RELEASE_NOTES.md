# OpsPilot AI 1.0.0: release notes

Release candidate prepared in Module 19 (integration, security testing and release readiness), 2026-12-01.

OpsPilot AI answers business questions about a company database without ever connecting to it. An administrator
registers the database schema, a company-owned HTTP GET endpoint that runs SQL, and an AI provider. Users ask
questions; the AI interprets them against the registered schema, writes SQL, and a security guard approves the SQL
with the user's current permissions (adding row-level restrictions) before it runs once through the company API. The
result is normalized, explained by the AI (every number checked against the data), charted and exportable.

## What is in 1.0.0

| Area | Module | Status |
| --- | --- | --- |
| Project foundation, configuration, error format, logging | 01, 02 | Complete |
| Authentication: sign-in, refresh-token rotation and reuse detection, lockout, rate limits, password reset | 03 | Complete |
| Dynamic RBAC: roles, system and data permissions, row filters, explicit deny, expiry | 04 | Complete |
| Design system, application shell, responsive layouts, light and dark themes | 05 | Complete |
| Schema registry: tables, columns, relationships, JSON import and export | 06 | Complete |
| External GET SQL API connector with SSRF protection and encrypted credentials | 07 | Complete |
| AI provider layer (NVIDIA, OpenAI-compatible), bounded retries, usage records | 08 | Complete |
| Question understanding and business terms | 09 | Complete |
| SQL generation | 10 | Complete |
| SQL security and execution guard (single-use approvals, row-level rewriting) | 11 | Complete |
| Query execution, result normalization, history | 12 | Complete |
| Answer generation and insights (validated against the result) | 13 | Complete |
| **Chat interface (conversations, follow-ups, persisted messages)** | **14** | **Not built** (see below) |
| Visualizations, KPI cards and drill-down | 15 | Complete (shown with the execution result) |
| Exports and reports (CSV, Excel, PDF, PNG) | 16 | Complete |
| Settings, audit log, retention and usage monitoring | 17 | Complete |
| Production deployment, management script, backups, upgrades | 18 | Complete |
| Integration, security testing, release readiness | 19 | Complete |

## Changes in Module 19

### Security fixes

1. **Approved SQL was written to the application logs.** HTTPX logs every request line at `INFO`, and a connector
   request carries the approved SQL in its query string, including row-filter values and other literals. With the
   default `LOG_LEVEL=INFO`, every executed query therefore reached the logs. The `httpx`, `httpcore` and `hpack`
   loggers are now held at `WARNING` or above whatever `LOG_LEVEL` is. Regression tests:
   `tests/test_logging.py::test_http_client_request_lines_are_never_logged`,
   `tests/e2e/test_security_regressions.py::test_connector_credentials_never_appear_in_responses_logs_or_audit`.

### Integration fixes

2. **Any permission change anywhere hid every user's results, answers and exports.** The permission fingerprint
   that binds an approval, a delivered result and an export to the user's access included the installation-wide
   authorization revision, which increases on every RBAC change (a new user's role, a new permission nobody holds).
   After any such change, all existing results were withheld, answers hidden and exports revoked for everyone, and
   all pending approvals were invalidated. The fingerprint now covers only the user's own decision (matched
   permission keys, allowed and denied columns, operations, row filters, SQL visibility), which still changes
   whenever the user's access to that query changes. Regression test:
   `tests/e2e/test_security_regressions.py::test_unrelated_permission_changes_do_not_withhold_results_or_exports`.
   *Upgrade note:* fingerprints stored before this release were computed with the revision, so results, answers and
   exports created before upgrading are withheld once (users run the query again). Approvals expire within minutes.

### New tests and tools

- `backend/tests/e2e/test_business_question_flow.py`: the complete 15-step workflow through the public API,
  including an application restart on the same database.
- `backend/tests/e2e/test_security_regressions.py`: 67 cross-module attacks (row-level bypass through joins, CTEs,
  derived tables, UNION, EXISTS, IN and scalar subqueries, proven by real execution; 26 hostile SQL statements;
  SQL and approval tampering; five permission changes between approval and execution; deactivation; cross-user
  access; DNS rebinding to six private addresses; redirects; malformed and oversized responses; timeouts without
  retry; credential leakage; export path traversal, privacy and expiry).
- `backend/tests/e2e/company_api.py`: a mock company GET SQL API that executes the SQL it receives on a sample
  database (SQLite, transpiled by SQLGlot).
- `backend/tests/e2e/demo_server.py` and `sample_schema.json`: run the real backend with a simulated AI provider
  and company API for browser walkthroughs (development only; not part of any image).

## Known limitations

- **No chat interface (Module 14).** Questions are asked one at a time on **Administration › SQL generation**
  (visible to users holding `ai.sql.generate`); the answer, charts and exports appear under the execution result.
  There are no conversations, follow-up questions with context, or persisted chat messages, so the chat retention
  setting from Module 17 has nothing to act on yet. Module 14 is planned as the next module.
- Business users reach the question page through the "Administration" section of the navigation (a consequence of
  the missing chat page).
- One backend process: rate limits, approval seals and background export tasks are in memory. Do not scale the
  backend horizontally.
- Large exports run inside the API process; a restart marks running exports as interrupted.
- Images are built on the server from source; there is no registry or signed image.
- Let's Encrypt and bring-your-own-certificate TLS modes, a real AI provider and a real company API were not
  exercised in the test environment (no outbound access); they were verified with simulated services.

See [PROJECT_STATUS.md](PROJECT_STATUS.md) for test results and
[docs/deployment/PRODUCTION_READINESS.md](docs/deployment/PRODUCTION_READINESS.md) for the go-live checklist.
