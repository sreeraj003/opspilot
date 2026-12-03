# OpsPilot AI: project status

## Current module

**Module 14: Conversational AI, chat sessions and context management.** Completed on 2026-12-01. Awaiting the
project owner's review. Built after the Module 19 release pass, on top of Modules 01 to 13 and 15 to 19, which are on
`main`. Reference: [docs/CONVERSATIONS.md](docs/CONVERSATIONS.md) (with a multi-turn example). Release notes:
[RELEASE_NOTES.md](RELEASE_NOTES.md). Go-live checklist:
[docs/deployment/PRODUCTION_READINESS.md](docs/deployment/PRODUCTION_READINESS.md).

### Change 2026-12-02: everyday business language in chat

Chat now understands everyday business wording without needing a business term for every word: concepts such as
profit or average order value are worked out from the registered columns (validated and authorized like any field)
and the answer says how ("How I worked this out: ..."). Greetings, thanks and "what data do you have" get a friendly
reply instead of a failure, and every user-facing chat message is in plain business language. Registered terms still
win. An administrator can switch to strict mode (Settings, AI provider, "Understand everyday business wording", or
`AI_UNDERSTAND_INFER_MEANINGS=false`). Migration `0016` allows the `conversation` outcome in the understanding audit.
See [docs/QUESTION_UNDERSTANDING.md](docs/QUESTION_UNDERSTANDING.md) section 5.

## Completed modules

| Module | Scope | Status |
| --- | --- | --- |
| 01-02 | Foundation, configuration, database layer | Complete |
| 03 | Authentication | Complete |
| 04 | Dynamic RBAC | Complete |
| 05 | Design system and shell | Complete |
| 06 | Schema registry | Complete |
| 07 | External GET SQL API connector | Complete |
| 08 | AI provider layer | Complete |
| 09 | Question understanding | Complete |
| 10 | SQL generation | Complete |
| 11 | SQL security and execution guard | Complete |
| 12 | Query execution | Complete |
| 13 | Answer generation and insights | Complete |
| 14 | Conversations: chat sessions, follow-ups, clarifications, context | Complete (awaiting review) |
| 15 | Visualizations | Complete (in the execution result view and in conversation replies) |
| 16 | Exports and reports | Complete |
| 17 | Settings, audit, usage | Complete |
| 18 | Production deployment | Complete |
| 19 | Integration, security, release readiness | Complete |

## Module 14: what was implemented

A conversational layer over the existing pipeline. Each message runs, in a background task, through the
`ConversationOrchestrator`: current permissions, data source, pending clarification, limited context, then Module 09
understanding, Module 10 generation, Module 11 validation (a new single-use approval), Module 12 execution, Module 13
answer and the Module 15 chart recommendation. Nothing is skipped and nothing from an earlier turn (approval,
execution, authorization, result) is reused. Route handlers never generate, validate or run SQL.

- **Sessions**: create (one data source each), list by recent activity, search (titles and message text), rename,
  archive, restore, delete; private to their owner (`404` for anyone else, administrators included).
- **Messages**: gap-free ordering under a conversation row lock; idempotent `client_message_id`; one unfinished reply
  per conversation (partial unique index, `409` otherwise); text validation; per-user rate limit plus the modules' own
  limits; cancellation honoured only before execution (row lock shared with the orchestrator).
- **Follow-ups**: a compact rolling summary (no extra model call): the newest 3 completed turns (configurable, 24 h old
  at most) as their stored intents, up to 6 older questions in one line each, and the names the newest answer ranked,
  filtered by the user's current permissions inside Module 09. Rule-based detection is a hint: within an hour of the
  last turn the model also gets the context for other messages, marked as probably new. Never answer figures,
  results, SQL or failed turns. No RAG, embeddings or vector store.
- **Clarifications**: multi-round (3 by default), expiring (60 min), answered keys passed back so a question is never
  repeated, "ask something else instead".
- **Status stream**: events stored per reply and served as SSE with replay (`after` / `Last-Event-ID`); the reply
  continues and is stored whether or not anyone watches.
- **Recovery**: every failure is a controlled message with a category; unknown execution outcomes are never retried;
  answer failures keep the result and the answer is regenerated through Module 13 without re-running the query; a
  sweep marks stuck replies `interrupted` / `execution_outcome_unknown` and expires clarifications.
- **Retention (Module 17)**: the `conversation_retention_days` setting now exists and acts: deleted conversations are
  removed at the next sweep, inactive ones after the period; busy conversations are never removed; the audit log is
  kept and records each removal.
- **Security and audit**: answer text withheld when the result's delivery is no longer permitted (search too);
  artifacts resolved per read with current permissions; `ai.chat.use` permission (delegable, granted to
  Administrator); `chat_events` audit table (append-only) shown in the audit log as source "Conversations"; the
  message's correlation id is the request id of all module records of the turn; no question text, answers, rows,
  prompts or credentials in audit or logs.
- **Frontend**: Conversations page (`/chat`, sidebar item and "Ask a question" on the home page): conversation list
  with search and management, composer (Enter / Shift+Enter), live progress with cancel, clarification UI, failures
  with safe actions, and per reply the existing Module 12 result view (with the Module 13 answer, Module 15 charts and
  Module 16 export) plus a "How this was answered" view of the artifacts. Mobile: the list is a drawer.

### Tables and migration

`chat_sessions`, `chat_messages`, `chat_message_artifacts`, `chat_message_events`, `chat_events`, in
`2026_12_01_0015_create_conversation_tables.py` (indexes for ownership and recency, a GIN full-text index on message
content, partial unique indexes for idempotency and one unfinished reply; the `ai.chat.use` permission seeded and
granted to Administrator; `chat_events` protected by `audit_records_protect`). Upgrade, downgrade and upgrade again
verified; `alembic check` clean.

### API endpoints (under `/api/v1/chat`)

`GET /options`; `POST /sessions`, `GET /sessions`, `GET|PATCH|DELETE /sessions/{id}`; `POST|GET
/sessions/{id}/messages`; `GET /messages/{id}`, `GET /messages/{id}/artifacts`, `GET /messages/{id}/events` (SSE),
`POST /messages/{id}/cancel`, `POST /messages/{id}/regenerate-answer`; `GET /search`.

### Configuration

`CHAT_MAX_MESSAGE_CHARS`, `CHAT_RATE_LIMIT_PER_USER`, `CHAT_CONTEXT_MAX_TURNS`, `CHAT_CONTEXT_MAX_CHARS`,
`CHAT_CONTEXT_MAX_AGE_MINUTES`, `CHAT_CLARIFICATION_TTL_MINUTES`, `CHAT_MAX_CLARIFICATION_ROUNDS`,
`CHAT_PROCESSING_TIMEOUT_SECONDS`, `CHAT_SWEEP_INTERVAL_SECONDS`, `CHAT_STREAM_MAX_SECONDS`,
`CHAT_MAX_SESSIONS_PER_USER` (in both `.env` examples). No new dependencies.

### Changes to earlier modules

- Module 09: `understand(..., conversation=...)` accepts the limited conversation context (filtered by current
  permissions; extra prompt rules; prompt version suffix `conversation-v1`). Without it, behaviour is unchanged.
- Module 17: conversation retention is a real setting (the `unavailable` list is empty); audit source
  "Conversations".
- Frontend: `ApiClient.openStream` (authenticated SSE), Settings page test fixtures, `ai.chat.use` permission type.

### Commands executed and results (Module 14)

| Command | Result |
| --- | --- |
| `pytest -q` (baseline, before changes) with `TEST_DATABASE_URL` (PostgreSQL 16) | **1466 passed, 1 skipped** |
| `pytest -q` (full run after the changes) | 1527 passed, 4 failed, 1 skipped: the 4 were the migration and model inventories (new tables, head `0015`, permission and revision counts), updated |
| `pytest tests/database tests/chat` after updating them | **75 + 65 passed** (65 new conversation tests: sessions, messages, pipeline, clarifications, failures, follow-ups, stream, sweep and retention) |
| Total | **1531 passed, 1 skipped** (the opt-in live AI test) |
| `alembic upgrade head`, `downgrade 0014`, `upgrade head`, `alembic check` | OK, no drift |
| `npm run lint`, `npx tsc -b`, `npx vitest run`, `npm run build` | OK; **352 passed** in 45 files (18 new for the Conversations page and the SSE parser) |

### Known limitations (Module 14)

- Replies run as background tasks in the API process (one process, like exports). A restart marks unfinished replies
  `interrupted` or `execution_outcome_unknown`; nothing is re-run.
- The status stream's notifications are in-process; the stream also polls the database, so it works but is slower
  if the reply ran in another process.
- Follow-up detection is rule-based (English phrasing); an unclassified follow-up still gets the context within an
  hour of the previous turn, and the model decides.
- Search hides matches in withheld answers; its total counts only the current page's hidden matches.
- Not verified here against a live AI provider or company API (mocked in tests, as in earlier modules).

## Module 19: what was done

### End-to-end workflow (verified)

`backend/tests/e2e/test_business_question_flow.py` runs the 15-step flow through the public API on PostgreSQL:
administrator sign-in and installation settings; user, role and data permission (row filter, hidden column) created
through the API; schema and relationships imported; connector created, tested and activated; AI key entered through
the API (none in the environment) and tested; the user's question interpreted (unauthorized tables and columns absent
from the prompt); SQL generated without the row filter; the guard approves it and adds the filter; one GET request
to the company API, which **really executes** the SQL (`tests/e2e/company_api.py`, SQLite sample data via SQLGlot);
only the user's region comes back; approval replay rejected without a second request; answer validated against the
result; visualizations; CSV export downloaded (another user gets 404); 24 expected audit actions present with no
secrets; usage totals match (2 executions, 1 succeeded, 1 rejected, 1 row, 1 export, 1 download); then a new
application instance on the same database still delivers the result, answer, export, settings and stored AI key.

Step 13 ("chat displays answers") was covered by the execution result view on the SQL generation page. Module 14
(added later) now shows the same view in conversation replies.

### Security testing and fixes

`backend/tests/e2e/test_security_regressions.py` (67 tests) attacks the assembled workflow. All attacks below are
blocked; two real defects were found and fixed.

| Area | Tested | Result |
| --- | --- | --- |
| Row-level security | plain join, CTE, derived table, UNION, `OR 1=1`, self join, `IN` / `EXISTS` / scalar subqueries, outer join, all **executed** on sample data | Only permitted rows returned (or rejected) |
| SQL | stacked statements, DML, `SELECT INTO`, `FOR UPDATE`, unauthorized table and column (also quoted and upper-case), `SELECT *`, catalogs, `pg_sleep`, `pg_read_file`, `lo_import`, `current_setting`, `dblink`, `COPY`, `EXPLAIN`, `SET`, recursive CTE, comment evasion, UNION exfiltration, 11-way cross join | Never approved, nothing sent |
| Approvals | SQL changed after approval; approval row tampering (refused by a database trigger); replay; another user's approval | Rejected, nothing sent |
| Permissions between approval and execution | role removed, row filter changed, assignment expired, explicit deny added, execute permission removed, user deactivated | Rejected (or 401), nothing sent, approval unusable |
| Connector | DNS rebinding to 127.0.0.1, 10.0.0.5, 169.254.169.254, ::1, fd00::1, 0.0.0.0; redirect to metadata service; malformed JSON, HTML, wrong shapes, 4 MB response; read timeout | Refused before sending / not followed / failed safely; timeout is `outcome_unknown` and never retried |
| Credentials and logs | connector key in responses, audit API, audit tables, logs | Never present |
| Exports | another user's job, status, download and cancel; expired export; tampered file references (`../`, absolute, malformed) | 404 / refused by a check constraint and by the file store |
| Authentication | expiry, refresh reuse, revocation, deactivation, lockout, rate limits | Already covered by `tests/auth` (re-run, passing) |

**Fixed 1 (security): approved SQL in the logs.** HTTPX logged each request URL at `INFO`; connector URLs carry the
approved SQL with its literals. `configure_logging` now keeps `httpx`, `httpcore` and `hpack` at `WARNING` or above
(`app/core/logging.py`). Regression tests in `tests/test_logging.py` and the e2e suite.

**Fixed 2 (integration): any RBAC change withheld every user's results, answers and exports.** The permission
fingerprint included the global authorization revision, so creating a role for one user revoked everyone's exports,
withheld results and invalidated approvals. The fingerprint now covers only the user's own decision
(`permission_fingerprint` in `app/ai/sql_security/services/validation_service.py`); a change to that user's access
still withholds them (regression test included). Docs updated (`docs/SQL_SECURITY.md`, `docs/EXPORTS.md`).

### Integration review (no change needed)

API contracts between the frontend and backend (every admin page and the full analyst flow exercised in a browser),
consistent authentication (`get_current_principal` on every protected route) and authorization (system permissions
plus fresh data decisions with no cache in AI services), request-scoped sessions with rollback and close, engine
disposal on shutdown, a single error envelope, stale in-flight executions ended without retry, per-user concurrency
and rate limits, conversation-free ownership checks on executions, answers, visualizations and exports, migrations
0001 to 0014 (`alembic check` clean, covered by `tests/database/test_migrations.py`). No dead code, debug statements,
unused dependencies or hardcoded credentials were found; production startup already refuses placeholder and weak
secrets.

### Frontend verification

Headless Chromium against the real backend (`tests/e2e/demo_server.py`: simulated AI provider and company API) and
the Vite dev server: all 17 administrator pages render at 1280 px and 390 px with no horizontal overflow and no
error states; the analyst signs in, sees only their permitted navigation (SQL generation, Query executions, Export
history), asks the question, sees the summary, generated SQL, security validation with the applied row restriction,
runs it (one row, Kerala 4,800.75), gets a validated answer and a KPI card, downloads the CSV (`region,revenue` /
`Kerala,4800.75`), is refused the Users page ("Not available"), signs out and is sent to `/login` for protected
routes. The only console messages are the expected 401 from the silent refresh before sign-in.

### Files added and changed

Added: `RELEASE_NOTES.md`, `docs/deployment/PRODUCTION_READINESS.md`, `backend/tests/e2e/` (`__init__.py`,
`company_api.py`, `test_business_question_flow.py`, `test_security_regressions.py`, `demo_server.py`,
`sample_schema.json`).
Changed: `backend/app/core/logging.py`, `backend/app/ai/sql_security/services/validation_service.py`,
`backend/tests/test_logging.py`, `README.md` (e2e tests), `docs/SQL_SECURITY.md`, `docs/EXPORTS.md`, this file.
No migrations, no new dependencies, no new endpoints.

### Commands executed and results (Module 19)

| Command | Result |
| --- | --- |
| `pytest -q` (baseline, before changes) with `TEST_DATABASE_URL` (PostgreSQL 16) | **1395 passed, 1 skipped** |
| `pytest -q` (final) | **1466 passed, 1 skipped, 0 failed** (71 added: 1 end-to-end flow, 67 security regressions, 3 logging; the skip is the opt-in live AI test) |
| `pytest tests/e2e` | **68 passed** |
| `pytest tests/sql_security tests/query_execution tests/answers tests/exports tests/visualizations` after the fingerprint change | 411 passed, 4 failed in one run while other suites and a demo server shared the machine; the 4 (export and KPI timing tests) passed on two isolated re-runs (112 passed each). Final full run: 0 failures |
| `npm run lint`, `npx tsc -b`, `npx vitest run`, `npm run build` | OK; **334 passed** in 44 files; build OK (no frontend source changes) |
| Headless Chromium walkthrough (admin pages at 1280 and 390 px, analyst flow, CSV download, sign-out) | All passed; see "Frontend verification" |
| `docker compose config -q` (development), `docker compose -f docker-compose.prod.yml --profile tools config -q` | OK; both refuse to start without `POSTGRES_PASSWORD` |
| `docker compose -f docker-compose.prod.yml build` (sandbox CA via `BUILD_CA_FILE`) | Backend and frontend images built |
| `./deploy/opspilot init-env` + `install --domain opspilot.localtest --tls internal` on an empty Docker host | Migrations applied, db / backend / frontend / proxy healthy |
| `python -m app.cli create-admin --no-input` in the backend container | Administrator created |
| `./deploy/opspilot verify --login owner@example.com` | **Deployment verified**: schema current, administrator present, database and backend unpublished, non-root uids, export storage writable, HTTPS with verified certificate, security headers, anonymous 401, API schema hidden, HTTP→HTTPS 308, sign-in OK |

### Known limitations and risks

- (Resolved by Module 14) There was no chat interface at the time of this release pass.
- After upgrading to this release, results, answers and exports created earlier are withheld once (fingerprints
  were computed with the old formula). Pending approvals expire within minutes.
- One backend process (in-memory rate limits, approval seals and export runners); large exports run in the API
  process.
- Not verified here: a live AI provider, a live company API, Let's Encrypt and custom-certificate TLS (no outbound
  access in the test environment).
- The SQL guard is a second line of defense: the company API must use a read-only database account with its own
  timeouts (see the readiness checklist).

### Starting a fresh installation

```bash
git clone https://github.com/sreeraj003/opspilot.git && cd opspilot
./deploy/opspilot install --domain opspilot.company.com --tls admin@company.com   # or --tls internal
./deploy/opspilot create-admin
./deploy/opspilot verify --login admin@company.com
```

Then follow [docs/deployment/PRODUCTION_READINESS.md](docs/deployment/PRODUCTION_READINESS.md) sections 2 to 6.

### Next steps

1. (Done in Module 14.)
2. An acceptance test against the real company API and AI provider (readiness checklist section 6).
3. Before horizontal scaling: shared rate limits and an external export worker.

## Module 18: what was implemented

References: [docs/deployment/](docs/deployment/) (INSTALLATION, PRODUCTION, ENVIRONMENT, SECURITY, BACKUP_RESTORE,
UPGRADE, TROUBLESHOOTING), README "Production installation", ARCHITECTURE.md section 18a.

- **Production stack** (`docker-compose.prod.yml`): Caddy 2.10 reverse proxy (only published service; HTTPS via Let's
  Encrypt, its internal CA or your certificate; HTTP→HTTPS; security headers and CSP; body size and timeouts), backend,
  frontend, PostgreSQL 16 with `postgres_data`, `export_data`, `caddy_data` volumes; internal `data`, `edge_api`,
  `edge_web` networks plus a backend-only `egress`; health checks and `depends_on: service_healthy`;
  `restart: unless-stopped`; configurable CPU/memory limits; rotated JSON logs; read-only root filesystems,
  `cap_drop: ALL`, `no-new-privileges`. Same-origin app and API (`VITE_API_BASE_URL=/`), API docs not routed.
- **Images**: backend entrypoint (`serve` / `migrate` / any command) validates configuration, waits for the database,
  then migrates (development) or checks the schema (production) before starting one uvicorn worker with trusted proxy
  headers; frontend on `nginx-unprivileged` (uid 101) with `/healthz` and no-cache HTML. Optional `BUILD_CA_FILE`
  BuildKit secret for TLS-intercepting proxies (never stored in images); development Compose uses it too.
- **Controlled migrations**: one-shot `migrate` service; all revisions in one transaction under a PostgreSQL advisory
  lock; `python -m app.cli migration-status` (0 current, 3 pending, 4 database newer than release); the production
  backend refuses to start on a pending or newer schema.
- **Configuration**: `.env.production.example` (every application setting plus deployment, resource and backup
  settings); production validation now also requires `CONNECTOR_ENCRYPTION_KEY`, refuses placeholder `SECRET_KEY`,
  weak/default/user-name database passwords and non-`https://` origins and frontend URL; `python -m app.cli
  check-config` (summary without values) and `wait-for-database`. `REFRESH_REUSE_GRACE_SECONDS` added to
  `.env.example` (it was the one undocumented setting).
- **Management script** `deploy/opspilot`: `check`, `init-env` (generates `POSTGRES_PASSWORD`, `SECRET_KEY`,
  `CONNECTOR_ENCRYPTION_KEY`; `.env` mode 600; never overwrites), `install`, `create-admin` (existing Module 03
  bootstrap), `verify [--login]`, `start`, `stop`, `restart`, `status`, `logs`, `cli`, `migrate`, `backup [--verify
  --with-exports --with-env --prune]`, `verify-backup`, `restore` (new database then rename; previous kept),
  `upgrade` (verified backup, `:rollback` images, build, config check, migrate, start; automatic rollback when a
  migration fails), `rollback`, `uninstall [--delete-data]` (volumes kept unless typed `DELETE <project>`).
- **Fix found during verification**: `rotate-connector-keys` re-encrypted connector credentials only, so after a key
  rotation the AI provider keys stored by Module 17 became unreadable. It now also re-encrypts `installation_secrets`
  (audited as `secrets_rotated`, counts only).

### Files added and changed

Added: `docker-compose.prod.yml`, `.env.production.example`, `deploy/opspilot`, `deploy/Caddyfile`,
`deploy/no-extra-ca.pem`, `deploy/certs/README.md`, `deploy/trust/README.md`, `backend/docker-entrypoint.sh`,
`backend/app/cli/operations.py`, `backend/tests/test_deployment_cli.py`, `backend/tests/admin/test_secret_rotation.py`,
`docs/deployment/*.md` (7 guides).

Changed: `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml` (build secret,
`REFRESH_REUSE_GRACE_SECONDS`), `.env.example`, `.gitignore`, `backend/app/core/config.py`, `backend/app/cli/__main__.py`,
`backend/app/admin/settings/secrets.py`, `backend/app/models/admin_audit.py`, `backend/migrations/env.py`, tests that
build production settings (now from a complete valid production base), `README.md`, `ARCHITECTURE.md`, this file.

### Tables and migrations

None. (The migration environment gained an advisory lock; no schema change.)

### Installation and startup commands

```bash
./deploy/opspilot install --domain opspilot.company.com --tls admin@company.com
./deploy/opspilot create-admin
./deploy/opspilot verify --login admin@company.com
./deploy/opspilot start | stop | restart | status | logs
./deploy/opspilot backup --verify   |   restore <file>   |   upgrade   |   rollback   |   uninstall [--delete-data]
```

### Commands executed and results (Module 18)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1395 passed, 1 skipped** (1373 before; 22 added; the skip is the opt-in live AI test) |
| `npm run lint`, `npx tsc -b`, `npx vitest run`, `npm run build` | OK; **334 passed**; build OK (no frontend source changes) |
| `shellcheck -S warning deploy/opspilot backend/docker-entrypoint.sh` | clean |
| `docker compose -f docker-compose.prod.yml --profile tools config -q`, `docker compose config -q` | OK |
| `docker compose -f docker-compose.prod.yml build` (committed Dockerfiles, sandbox CA via `BUILD_CA_FILE`) | Both images built |
| `./deploy/opspilot install --domain opspilot.localtest --tls internal` on an empty Docker host (twice, the second with the final code) | Secrets generated, `.env` 600, images built, migrations 0001→0014, all four services healthy in ~35 s |
| `./deploy/opspilot create-admin` in a pseudo-terminal; second bootstrap attempt | Created, password not echoed; second attempt refused |
| `./deploy/opspilot verify --login owner@...` | All checks OK: healthy services, valid config, schema current, db/backend unpublished, uid 10001/101, export volume writable, HTTPS with verified internal-CA certificate, health without connection details, CSP/HSTS/nosniff/frame/referrer headers, no `Server`/`Via`, anonymous `/api/v1/auth/me` 401, `/openapi.json` not served, HTTP 308 redirect, sign-in + protected request 200 |
| Headless Chromium through `https://opspilot.localtest` | Sign-in, reload keeps the session (cookie `Secure; HttpOnly; SameSite=Strict`), Settings / AI provider / Connectors / Export history pages render; only console message is the expected 401 refresh before sign-in; no CSP violations |
| Client address | Spoofed `X-Forwarded-For: 6.6.6.6` ignored; audit records the address the proxy saw |
| Docker daemon stopped and started with the stack running (server restart) | All containers back and healthy without intervention; administrator, data and internal CA intact; sign-in OK |
| `backup --verify`; damaged copy | 216 KB dump, checksum OK, full test restore (43 tables, 0014); damaged file refused by checksum |
| `restore <file> --yes` after changing a marker row | Safety backup taken, marker back to the backed-up value, previous database kept as `opspilot_before_restore_*` |
| Existing installation: downgrade to 0013, start backend; then `migrate` | Backend refused (`Migrations are pending`, exit 3); `migrate` took a verified backup and applied 0013→0014 |
| Failing migration (conflicting table created by hand) | Error reported, transaction rolled back (still 0013, no partial tables), backend stayed stopped |
| `upgrade`; `rollback --yes`; rollback with a newer schema (`0099`) | Upgrade OK with `:rollback` tags; rollback OK; newer schema refused with restore instructions |
| AI and connector configuration | `NVIDIA_API_KEY`/`NVIDIA_MODEL`/`CONNECTOR_ALLOWED_HOSTS` reported configured by `check-config`; AI key stored via Settings API encrypted (absent from `pg_dump` and all logs) |
| Encryption key rotation on the stack (new key, previous key, `cli rotate-connector-keys`, previous removed) | "1 changed"; stored AI key still readable afterwards (was unreadable before the fix) |
| Documented PostgreSQL password rotation (SECURITY.md) | Applied; backend reconnected; `verify` OK |
| Module 16 export tests inside the production backend image (read-only root, all caps dropped, uid 10001) | **41 passed** (CSV, Excel, PDF, PNG generation and downloads) |
| `uninstall` then `install` | Volumes kept; data and administrator back |
| `uninstall --delete-data` (wrong, then correct confirmation) | Wrong text refused; correct text took a final backup and removed containers, images, volumes; `.env` and backups kept |
| Secrets in images / logs | No `.env`, CA file or secret variable in the images; database password and API keys absent from every container log |

### Not tested here

- **Let's Encrypt and your-own-certificate TLS modes**: the sandbox has no public DNS; only `tls internal` was exercised.
- **A real server reboot and systemd**: simulated by stopping and starting the Docker daemon.
- **A live AI provider and a live company API**: outbound access is blocked in the sandbox. Configuration, encrypted
  storage and rotation were verified; generation through a real provider and connector was not. End-to-end export of a
  real query result through the deployed stack was therefore not run; export generation and download were verified by
  the Module 16 tests running inside the production image.
- `upgrade` was exercised with the same release (no schema change between builds); a cross-release upgrade was
  simulated by downgrading the schema to 0013 and migrating.
- PostgreSQL major-version upgrade (documented as dump and restore).

### Known limitations (Module 18)

- One backend process (in-memory rate limits, approvals and runners); large exports run in the API process.
- Images are built on each server from source; no registry or signed images.
- `VITE_API_TIMEOUT_MS` changes need a rebuild; the proxy has no own rate limiting (the application's limits apply).
- Rolling back after a schema-changing upgrade requires restoring the pre-upgrade backup.
- The internal-CA mode requires distributing the proxy's root certificate to clients.

## Module 17: what was implemented

References: [docs/ADMINISTRATION.md](docs/ADMINISTRATION.md), ARCHITECTURE.md section 17, README "Administration,
audit and usage".

- **Installation settings** (`app/admin/settings/`): sections general (name, timezone, locale, currency), AI provider
  (provider, models, base URL, temperature, output tokens, timeout, retries), query limits (16 limits on generated SQL,
  the guard, approvals, execution and rate limits), retention (audit, AI usage, query results, export files) and
  security (lockout, session lifetimes, reset links, denial recording), plus a read-only connector summary and Module
  16's export settings. Pydantic and per-field rules validate every value; environment values are ceilings that
  settings can tighten but never loosen; invalid stored values are ignored, logged and flagged. Validate and AI test
  endpoints check values without saving. Changes are audited field by field (old and new values, never secrets).
- **Secrets**: AI API keys are write-only, encrypted with the Module 07 cipher in `installation_secrets`, and never
  returned, logged or audited; the environment OpenAI-compatible key is never sent to an administrator-entered URL.
- **Audit log** (`app/admin/audit/`): one search over the twelve append-only audit tables of Modules 02 to 17 with
  date range, area, category, action, actor, outcome and resource filters, bounded pagination and counts, actor names
  only for `users:read`, SQL security metadata only for `ai.sql.security.audit`, and redaction of credentials, content
  and SQL literals. New `admin_audit_events` for settings, keys, tests, retention runs and permission denials. A
  database trigger refuses `DELETE` (except retention) and `UPDATE` (except clearing a reference) on every audit table.
- **Retention**: audit and AI usage retention periods (empty keeps forever), applied in bounded batches by a periodic
  runner (`AUDIT_RETENTION_INTERVAL_SECONDS`) or on demand (`audit.manage`), and audited.
- **Usage monitoring** (`app/admin/usage/`): AI requests, success rate, latency and provider-reported tokens (null
  when none were reported; cost always unavailable), query executions, success rate and duration, connector calls and
  health, exports and downloads, active users, sign-ins, errors; time series per hour or day in a timezone; system
  health with recent errors. Every range is bounded (366 days, hourly 14 days).
- **Permissions**: `audit.read` (delegable), `audit.manage`, `usage.read` (delegable), granted to the administrator
  role by the migration; settings reuse `settings:read` / `settings:manage`.
- **Frontend**: `features/admin/`, pages **Settings** (`/admin/settings`, tabs General, AI provider, Query limits,
  Retention, Security, Exports, Connectors), **Audit log** (`/admin/audit`), **Usage** (`/admin/usage`, Recharts) and
  **System health** (`/admin/health`); navigation items gated by permission; the footer shows the installation name.

### Tables

`admin_audit_events`, `installation_secrets`. New indexes on `auth_events (event_type, created_at)`,
`export_jobs (created_at)` and `sql_execution_records (created_at)`.

### Migrations

`0014_create_admin_audit_and_settings_tables` (`2026_12_01_0014_create_admin_audit_and_settings_tables.py`): both
tables, the three indexes, the `audit_records_protect()` trigger function with delete triggers on all twelve audit
tables and update triggers on the eight that had none, and the three permissions granted to the administrator role
(authorization revision bumped). `downgrade()` reverses all of it and removes the `installation.*` settings.

### API endpoints (under `/api/v1`)

`GET /admin/settings`; `GET /admin/settings/{section}`; `POST /admin/settings/{section}/validate`;
`PUT /admin/settings/{section}`; `PUT` and `DELETE /admin/settings/ai/credentials/{provider}`;
`POST /admin/settings/ai/test`; `GET /installation/profile`; `GET /admin/audit/facets`; `GET /admin/audit/records`;
`GET /admin/audit/records/{source}:{id}`; `GET /admin/audit/retention`; `POST /admin/audit/retention/apply`;
`GET /admin/usage/summary`; `GET /admin/usage/timeseries`; `GET /admin/usage/connectors`; `GET /admin/usage/health`.
Permissions per endpoint are in [docs/ADMINISTRATION.md](docs/ADMINISTRATION.md).

### New configuration and dependencies

`AUDIT_RETENTION_INTERVAL_SECONDS` (21600; 0 disables), in `.env.example` and `docker-compose.yml`. No new backend or
frontend dependencies (Recharts was added in Module 15).

### Commands executed and results (Module 17)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1373 passed, 1 skipped** (1296 before; 77 added; the skip is the opt-in live AI test) |
| `pytest -q tests/admin` | **77 passed** (9 unit tests; 68 PostgreSQL API tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0013 → 0014`, no drift, back to `0013`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **334 passed** in 44 files (308 before; 26 added, 1 moved) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK |

Earlier tests updated (not weakened): migration head, revision chain, file list, downgrade step and authorization
revision numbers for 0014; table conventions for the new tables; the Module 03 settings API test now creates its
administrator account in the database (settings changes are audited against it); the export settings test moved from
the Export history page to the Settings page.

**Backend tests added**: field rules and ceilings, invalid stored values, effective settings and the environment key
rule, redaction and SQL literal masking, date ranges; settings read, validate, update, reset, ceilings, disable-only
switches, business settings and export settings round trips, encrypted write-only keys (never in responses, logs or
audit), AI test with unsaved values, saved values used by the running features, permission checks and denial recording with throttling;
audit search across areas, ordering, pagination bounds, filters, invalid parameters, access, actor visibility, the
405 and database-trigger immutability, detail redaction, restricted SQL security metadata, facets, retention (only
expired rows, audited); usage totals from records, missing tokens as unavailable, empty ranges, queries, connectors,
exports, active users, time series buckets, bounded ranges, permissions and system health.

**Frontend tests added**: settings (sources and ceilings, validate then save only changes, server field problems,
reset, read-only access, write-only keys, AI test of unsaved values, not-applicable settings, connector summary,
export settings, access gate, load failure), audit log (records, filters, redacted detail, restricted metadata,
retention for managers only, no edit actions, hidden navigation and gate), usage (totals, missing vs zero, charts,
metric and range changes, connector health, errors, gate) and system health (components, recent errors, audit link
by permission).

### Known limitations (Module 17)

- Settings are cached per backend process for up to 5 seconds, so other processes apply a change within 5 seconds.
- The access token lifetime and connector network rules remain environment-only.
- The retention runner, like the export worker, runs in the API process.
- Audit and usage ranges are bounded (366 days; hourly series 14 days); audit records cannot be exported.
- Cost is never reported because providers do not report prices.
- Conversation retention was not applicable until Module 14 added conversations.

## Module 16: what was implemented

References: [docs/EXPORTS.md](docs/EXPORTS.md), ARCHITECTURE.md section 16, README "Exports and reports".

**Exports come from persisted, re-authorized content.** A request names an execution, answer or saved visualization by
id and a format; the server loads the content through Modules 12, 13 and 15 and never accepts SQL, rows, chart data,
file names or paths.

- **Package** `backend/app/exports/`: `config.py` (limits, administrator overrides in `exports.config`), `schemas.py`,
  `sources.py` (`ExportSourceLoader`), `document.py`, `formatting.py`, `generators/` (CSV, XLSX with openpyxl, PDF
  with ReportLab, PNG charts with Matplotlib), `storage.py`, `service.py` (`ExportService`), `runner.py` (background
  jobs and cleanup), `factory.py`; routes in `app/api/routes/exports.py`; tests in `backend/tests/exports/`.
- **Content and formats**: query results (CSV, Excel, PDF), business answers (PDF), charts (PDF, PNG; saved or
  recommended), combined reports (PDF: question, answer, key metrics, charts, result table; sections optional).
- **Security**: authentication and backend authorization on every call; export permission checked separately from
  view permission, plus the data permission's export flag; current column and row restrictions applied through the
  Module 12 delivery; owner-only jobs and files (others get 404); permissions re-checked when a background job starts
  and at every download (revoked exports lose their file); unpredictable 256-bit file keys, strict path checks, no
  symlinks, SHA-256 verification; attachments with `no-store`, `nosniff` and a sandbox CSP; audit of request,
  generation, failure, denial, download, cancel, expiry, revocation, deletion and configuration changes, with no
  values in audit rows or logs.
- **Limits and processing**: row limit, file size limit, generation time limit, PDF table row cap, in-progress and
  rate limits, enabled formats; small exports are immediate, large ones run in the background with status polling and
  cancel; retention with automatic expiry, cleanup of expired, interrupted and orphan files.
- **Formatting**: exact values with the company locale, currency and timezone; typed Excel cells with number formats
  (values over 15 significant digits kept as text); missing values never shown as zero; partial results, empty
  results, long text and large tables handled and stated; generation date, user and context in every document.
- **Frontend**: `features/exports/` (`ExportMenu`, hooks, labels), menus on the result view, answer panel and
  visualizations, **Export history** page (`/admin/exports`) with status, download, cancel, filters, pagination,
  expired/revoked/failed explanations and, for administrators, export settings and cleanup.

### Tables

`export_jobs`, `export_events`.

### Migrations

`0013_create_export_tables` (`2026_12_01_0013_create_export_tables.py`): both tables with checks, foreign keys and
indexes; a trigger that keeps a job's owner and content references fixed and an append-only trigger on events.
`downgrade()` drops them and removes the `exports.config` setting.

### API endpoints (under `/api/v1/exports`)

`POST /exports`; `GET /exports`; `GET /exports/options`; `GET /exports/{id}`; `GET /exports/{id}/status`;
`POST /exports/{id}/cancel`; `GET /exports/{id}/download`; `GET /exports/config`; `PUT /exports/config`;
`POST /exports/cleanup`. Permissions per endpoint are in [docs/EXPORTS.md](docs/EXPORTS.md).

### New configuration and dependencies

New settings, in `.env.example` and `docker-compose.yml`: `EXPORT_STORAGE_DIR`, `EXPORT_RETENTION_HOURS` (24),
`EXPORT_MAX_ROWS` (100000), `EXPORT_MAX_FILE_BYTES` (50 MiB), `EXPORT_MAX_GENERATION_SECONDS` (60),
`EXPORT_PDF_MAX_TABLE_ROWS` (500), `EXPORT_BACKGROUND_THRESHOLD_ROWS` (2000), `EXPORT_MAX_ACTIVE_PER_USER` (3),
`EXPORT_RATE_LIMIT_PER_USER` (20/min), `EXPORT_CLEANUP_INTERVAL_SECONDS` (300). Docker: an `export_data` volume at
`/app/exports` and `MPLCONFIGDIR=/tmp/matplotlib`.

Backend dependencies: `openpyxl==3.1.5`, `reportlab==5.1.2`, `matplotlib==3.11.2`; test-only `pypdf==7.2.0`.
No new frontend dependencies.

### Commands executed and results (Module 16)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1296 passed, 1 skipped** (1255 before; 41 added; the skip is the opt-in live AI test) |
| `pytest -q tests/exports` | **41 passed** (19 generator unit tests; 22 PostgreSQL API tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0012 → 0013`, no drift, back to `0012`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **308 passed** in 41 files (296 before; 12 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK |

Earlier tests updated (not weakened): migration head, revision chain, file list and downgrade steps for 0013, with a
new structure check that export tables hold no rows, SQL or paths; table conventions for the new tables; the query
execution page test now opens the export menu instead of the removed "Export CSV" button.

**Backend tests added**: generators (CSV exactness and formula protection, typed XLSX cells, digits beyond Excel
precision, long values, PDF content, landscape tables, PDF row cap, missing values, partial notices, chart PNGs for every chart
type, size and time limits) and API tests: every content and format, request shape (no rows, SQL, names or paths),
empty and missing values, export vs view permission, data export flag, answer and chart permissions, hidden columns
and restricted rows, other users (404 on create, status, download and cancel), revocation between generation and
download, expired and invalid ids, row and file size limits, background jobs, permission re-check before a background
job, cancel, cleanup of expired, interrupted and orphan files, retention configuration, history pagination and
filters, audit events and log redaction.

**Frontend tests added**: export menu (formats offered by the server only, ids-only requests, immediate download,
hidden without permission, background progress and download, cancel, permission and failure messages), answer and
chart export menus, export history (states, download, cancel, expired download, filters, access gate) and export
settings for administrators.

### Known limitations (Module 16)

- Background exports run as tasks in the API process; a restart ends running jobs (cleanup marks them
  `EXPORT_INTERRUPTED`). Multiple backend processes must share `EXPORT_STORAGE_DIR`.
- Revocation follows Module 12's permission fingerprint: any authorization revision change (even an unrelated role
  change) withholds earlier results, so exports generated before it are revoked at download.
- PDF/PNG fonts (DejaVu) cover Latin, Greek and Cyrillic; other scripts may not render.
- PDF tables are capped (`EXPORT_PDF_MAX_TABLE_ROWS`); CSV and Excel hold the full result.
- Chart exports use the saved configuration or the recommended chart; unsaved local changes are not exported.
- Exports need the Module 12 result payload, which is kept for `AI_SQL_EXEC_RESULT_RETENTION_MINUTES`.

## Module 15: what was implemented

References: [docs/VISUALIZATION.md](docs/VISUALIZATION.md), ARCHITECTURE.md section 15, README "Charts".

**Charts come from the delivered result.** The backend recommends configurations with fixed rules (no AI call); a
configuration names columns and presentation choices only, and the browser plots the rows Module 12 delivered.

- **Package** `backend/app/ai/visualizations/`: `schemas/` (strict `VisualizationConfig` discriminated by
  `chart_type`, one model per chart type; API views), `services/` (result context, deterministic recommendation,
  drill-down, `VisualizationService`), `generators/` (configuration builder, chart-type switch, server-side
  canonicalisation), `validators/` (label safety, configuration validation against the result), `formatters/`
  (company currency, locale, timezone per column), `policies/` (limits); tests in `backend/tests/visualizations/`.
- **`VisualizationService.generate_visualizations(execution_id, user_id)`**: permission and ownership checks, Module 12
  result with re-authorized delivery, integrity check, expiry, Module 13 column classification, recommendation,
  configuration building, validation, audit.
- **Chart types**: bar (vertical and horizontal), line, area, pie, donut, scatter (with a no-causation note), composed
  (bars and lines on one axis), data table and KPI cards. Measures on different scales get separate charts, never a
  second axis.
- **Interactions** (frontend): tooltips with exact formatted values, legend series toggles, chart-type switch among the
  server's suitable alternatives, sorting, category and date-range filters (labelled local; they never query), chart
  or table view, fullscreen, responsive layout, save and update.
- **Drill-down**: a selection becomes a new `BusinessIntent` (period → time range, category → filter, optional
  permitted breakdown), re-authorized with Module 09 and stored; the SQL generation page then generates SQL for it,
  which must pass validation and get a new approval. Approvals are never reused.
- **Limits**: points, categories, pie slices, series, labels, configuration size, saved count, rate limit; partial
  results are marked on every configuration.
- **Saved visualizations**: `ai_visualizations` stores the configuration only; opening one re-checks access and
  withholds it if permissions changed or the result expired.

### Tables

`ai_visualizations`, `ai_visualization_events`.

### Migrations

`0012_create_visualization_tables` (`2026_11_30_0012_create_visualization_tables.py`): both tables with checks,
foreign keys and indexes; a trigger that keeps a saved visualization's references fixed and an append-only trigger on
events; inserts `ai.visualization.use`, grants it to Administrator and bumps the authorization revision. `downgrade()`
removes all of this.

### API endpoints (under `/api/v1/ai`)

`POST /visualizations/generate`; `GET /visualizations/{id}`; `GET /executions/{execution_id}/visualizations`;
`POST /visualizations`; `PATCH /visualizations/{id}`; `DELETE /visualizations/{id}`;
`POST /visualizations/drilldown/options`; `POST /visualizations/drilldown`. All authenticated, require
`ai.visualization.use` and `ai.sql.execute`, own executions only, audited and `no-store`; generate and drill-down are
rate limited per user.

### New configuration and dependencies

New settings, in `.env.example` and `docker-compose.yml`: `AI_VIZ_MAX_CHART_POINTS` (500), `AI_VIZ_MAX_CATEGORIES`
(50), `AI_VIZ_MAX_PIE_CATEGORIES` (8), `AI_VIZ_MAX_SERIES` (6), `AI_VIZ_TABLE_PAGE_SIZE` (50),
`AI_VIZ_MAX_LABEL_LENGTH` (60), `AI_VIZ_MAX_CONFIG_BYTES` (32768), `AI_VIZ_MAX_SAVED_PER_EXECUTION` (20),
`AI_VIZ_RATE_LIMIT_PER_USER` (30/min). No new dependencies (Recharts 3.11.3 was added in Module 13); the Vite build
puts Recharts in its own `charts` chunk.

### Commands executed and results (Module 15)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1255 passed, 1 skipped** (1184 before; 71 added; the skip is the opt-in live AI test) |
| `pytest -q tests/visualizations tests/database` | **144 passed** (47 unit tests for recommendation and validation; 24 PostgreSQL API tests; database tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0011 → 0012`, no drift, back to `0011`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **296 passed** in 39 files (277 before; 22 added, 3 answer chart tests moved) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK (Recharts in a separate `charts` chunk, loaded only when a result is charted) |

Earlier tests updated (not weakened): migration head, revision chain, file list, downgrade steps, authorization
revisions and the `ai.%` permission set for 0012, with a new structure check that visualization tables hold no rows,
SQL or credentials; table conventions for the new tables. In the frontend, the answer panel's chart tests moved to the
visualization tests, and one answer loading test now answers the follow-up detail request it makes and waits for the
settled view (it passed only by timing before).

**Backend tests added**: recommendation rules (empty, table fallback, KPI, line, composed, different scales, bar
orientation, donut conditions, scatter, partial results, limits), configuration validation (unknown and withheld
columns, labels with markup or code, formats, unsuitable charts, hidden series, KPI values, filters, metadata,
size), and API tests: generation, line, KPI, empty, truncated, table fallback, client rows rejected, failed, unknown
and expired executions, integrity tampering, permissions and ownership, withheld columns, permission change, export
flag, save, update and delete, save validation, answer link, save limit, rate limit, de-DE/EUR formatting, category
drill-down through new SQL generation and a new approval, time drill-down, invalid selections and code-like values.

**Frontend tests added**: chart data (gaps not zeros, local filters and sorting, point cap, chart-type switching,
fixed palette), formatting (no assumed currency, locale and currency, percentage points, exact decimals), and panel
tests: execution id only, permission and ownership gating, table view, local category filter with no request,
chart-type switch, legend toggles, KPI and partial-result notices, empty state, server errors, more views, save sends
no rows, open, update and delete saved, withheld saved visualization, and drill-down to SQL generation.

### Known limitations (Module 15)

- Charts appear in the execution result view (and, since Module 14, in conversation replies, which embed the same
  view).
- Chart-type switching and local filters are previewed in the browser; the server re-validates the configuration on
  save.
- Saved visualizations are per user; there is no sharing or dashboard builder (out of scope).
- Like answers, a saved visualization is withheld whenever the authorization revision changes (Module 12 fingerprint).
- Drill-down supports one selection on a time or category column; breakdowns are limited to permitted string or
  boolean columns of related tables.

## Module 13: what was implemented

References: [docs/ANSWER_GENERATION.md](docs/ANSWER_GENERATION.md), ARCHITECTURE.md section 14, README "Business
answers".

**Answers come from the actual result.** The only input is an execution id; the backend loads the re-authorized
result, calculates every number with `Decimal`, and validates every model sentence against the data.

- **Package** `backend/app/ai/answers/`: `schemas/` (`BusinessAnswer` with KeyFinding, Metric, Comparison, Trend,
  Ranking, Distribution; strict LLM output; API views), `services/` (result context and integrity, calculations,
  formatting preferences, terms, fallback text, `AnswerGenerationService`), `insights/` (deterministic engine and fact
  registry), `validators/` (sufficiency and limitations, number extraction, factual claim validator), `prompts/`
  (versioned `answer-generation-v1`), `formatters/` (locale, currency, timezone); tests in `backend/tests/answers/`.
- **`AnswerGenerationService.generate_answer(execution_id, requesting_user_id)`**: permission and ownership checks,
  Module 12 result with re-authorized delivery, integrity check against stored metadata, column classification,
  sufficiency, insights, prompt, Module 08 `LLMService`, strict parsing, factual validation, at most one regeneration
  with feedback, backend-written fallback, deterministic confidence, persistence and audit.
- **Calculation engine**: sum, average, minimum, maximum, count, absolute difference, percentage change,
  contribution, ratio and period over period; nulls are missing (never zero); zero denominators are undefined;
  documented `ROUND_HALF_UP` rounding (percentages 2 places, averages and ratios 4).
- **Insight engine**: trends (3+ periods, ±2 % stable band, 20 % notable change threshold), latest-period comparison,
  rankings with ties and completeness, distributions only for complete additive data, totals only when valid, chart
  suggestion.
- **Factual validation**: numbers, percentages (corrected when exactly one fact fits), direction and ranking words,
  fact ids, columns, metric names and row references; rejects causes, significance, completeness claims on partial
  data, withheld columns and code; required limitations always included.
- **Sufficiency**: empty (never zero), single row, truncated, row limit, nulls, missing expected columns, incomplete
  comparison, unsupported types, no numeric columns, withheld columns, partial period, duplicate labels, sampled
  context, model unavailable; integrity failures are refused.
- **Formatting**: company currency and locale from application settings or `BUSINESS_CURRENCY` / `BUSINESS_LOCALE`,
  company timezone; no currency assumed.
- **Audit and observability**: immutable `ai_answer_records`, append-only `ai_answer_events` (no answer text, values,
  SQL or prompts), Module 08 usage records, latency, attempts and issue codes.
- **Frontend**: Business answer panel in the execution result view: Generate answer, loading and error states, direct
  answer, summary, findings, metrics, comparisons, trends, rankings, distributions, caveats, limitations, confidence
  and validation badges, empty and partial-result notices, Recharts line or bar chart of the delivered rows (loaded on
  demand), Copy answer, Regenerate, View source query (only with SQL visibility) and View results.

### Tables

`ai_answer_records`, `ai_answer_events`.

### Migrations

`0011_create_answer_generation_tables` (`2026_11_30_0011_create_answer_generation_tables.py`): both tables with
checks, foreign keys and indexes; the immutability trigger on records and the append-only trigger on events; inserts
`ai.answer.generate`, grants it to Administrator and bumps the authorization revision. `downgrade()` removes all of
this.

### API endpoints (under `/api/v1/ai`)

`POST /answers/generate`; `GET /answers/{answer_id}`; `GET /executions/{execution_id}/answers`;
`POST /answers/{answer_id}/regenerate`. All authenticated, require `ai.answer.generate` and `ai.sql.execute`, audited
and `no-store`; generate and regenerate are rate limited per user.

### New configuration and dependencies

New settings, in `.env.example` and `docker-compose.yml`: `AI_ANSWER_RATE_LIMIT_PER_USER` (10/min),
`AI_ANSWER_MAX_CORRECTIONS` (1), `AI_ANSWER_MAX_MANUAL_REGENERATIONS` (3), `AI_ANSWER_MAX_OUTPUT_TOKENS` (1500),
`AI_ANSWER_MAX_CONTEXT_ROWS` (50), `BUSINESS_CURRENCY` (empty: not configured), `BUSINESS_LOCALE` (`en-US`).
New frontend dependency: `recharts` 3.11.3 (exact version). No new backend dependencies.

### Commands executed and results (Module 13)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1184 passed, 1 skipped** (1107 before; 77 added; the skip is the opt-in live AI test) |
| `pytest -q tests/answers` | **77 passed** (50 unit tests: calculations, formatting, insights, claims; 27 PostgreSQL API tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0010 → 0011`, no drift, back to `0010`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **277 passed** in 37 files (257 before; 20 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK (the chart is a separate chunk loaded only when an answer has a chart) |

Earlier tests updated (not weakened): migration head, revision chain, file list, downgrade steps, authorization
revisions and the `ai.%` permission set for 0011, with a new structure check that answer tables hold no prompt, raw
reply, SQL or rows; table conventions for the new tables.

**Backend tests added** (mocked LLM only, no live key): calculation rules (nulls, zero denominators, negative
previous values, rounding), formatting (locales, currencies, no assumed currency, timezones), insights (trends,
comparisons, rankings with ties, distributions, truncation), claim validation (wrong numbers and percentages, causal
and significance claims, completeness on partial data, direction, ranking, withheld columns, code), and API tests:
verified answer, prompt contents without SQL or secrets, single metric, aggregates, percentage correction, one
regeneration, malformed output, provider failure, empty result, nulls, truncation, missing columns, failed and unknown
executions, client rows rejected, other users' executions and answers, permission change (withheld), sensitive
columns, integrity tampering, expired result, regeneration limit, rate limit, audit without data, SQL visibility and
de-DE/EUR formatting.

**Frontend tests added**: execution id only in the request, verified answer rendering with backend display values,
loading state, server and rate-limit errors, empty result (not zero), partial-result warning, corrected and
interpretation markers, chart from delivered rows and chart data rules, locale and currency axis formatting, Copy
answer, Regenerate and the regeneration limit, source query only with SQL visibility, View results link, latest stored
answer, withheld answer, and no answer panel without permission, for failed executions or for other users'
executions.

### Known limitations (Module 13)

- Any authorization revision change alters the permission fingerprint (Module 12 behaviour), so stored answers are
  withheld after unrelated permission changes such as creating another user.
- Answers need the result payload, kept only for Module 12's retention period.
- Number matching accepts values within half a unit of the written precision and small counts; a coincidental match
  with an unrelated cell is possible.
- Currency and count columns are detected from column names and the intent.
- The backend locale table covers common locales; others fall back to their language's conventions.
- Rate limits are per process.
- The raw model reply is not stored; rejected claims are recorded by issue code only.

## Module 12: what was implemented

References: [docs/QUERY_EXECUTION.md](docs/QUERY_EXECUTION.md), ARCHITECTURE.md section 13, README "Query execution".

**Only approvals execute.** The single execute endpoint takes an approval id and no body. SQL from the client or the
LLM is never executed.

- **Package** `backend/app/ai/query_execution/`: `policies/`, `adapters/`, `validators/`, `normalizers/`,
  `repositories/`, `services/`, `schemas/`; tests in `backend/tests/query_execution/`.
- **`QueryExecutionService.execute_approved_query(approval_id, requesting_user_id)`**: ownership check, per-user
  advisory lock, stale sweep and concurrency limit, connector pre-check, `SQLExecutionGuard` (re-validate, consume,
  seal), Module 07 dispatch (claim once, HTTPX) with no database transaction open, validation, normalization,
  storage, delivery.
- **Single use and concurrency**: guard row lock, conditional consume/claim, partial unique index (one dispatched
  execution per approval), forward-only status trigger. Parallel requests for one approval run it once.
- **Uncertain outcomes**: `timed_out` or `outcome_unknown` when the request may have been sent; never retried; the
  execution id is the correlation id shared with the company API.
- **Validation and normalization**: exact `Decimal` parsing, consistent row shape, value kinds, sizes, nesting and
  control characters; only the approved projection is returned (extra columns withheld and counted); safe integers
  as numbers, large integers and decimals as exact strings, ISO dates, UTC datetimes; declared or inferred column
  types.
- **Limits**: duration, response bytes, rows, columns, cell length, nesting, normalized size, concurrency, rate and
  retention. Truncation always flagged with reasons; `limit_reached` when the query's own LIMIT was hit.
- **Delivery**: rows only for the requester; every read re-checks permissions with the Module 11 evaluation and
  withholds and deletes rows when anything changed; restricted view for auditors; SQL shown only with SQL view;
  results expire.
- **Export**: CSV with `ai.sql.result.export` and per-column export decision; formula injection neutralised;
  truncation header.
- **Audit**: append-only `sql_execution_events` with ids, hashes, counts and categories; no SQL, rows or secrets.
- **Frontend**: Query execution panel (Run query, status, results table with paging, empty state, partial result,
  withheld columns, Export CSV, details, executed SQL), Query executions history page (status and date filters,
  auditor scope) and execution detail page.

### Tables

`sql_execution_records`, `sql_query_result_metadata`, `sql_query_result_payloads`, `sql_execution_events`.

### Migrations

`0010_create_query_execution_tables` (`2026_11_27_0010_create_query_execution_tables.py`): the four tables with
checks, foreign keys, indexes and the partial unique index; the status/immutability trigger on records and the
append-only trigger on events; inserts `ai.sql.execute`, `ai.sql.execution.read_all` (admin only) and
`ai.sql.result.export`, grants them to Administrator and bumps the authorization revision. `downgrade()` removes all
of this.

### API endpoints (under `/api/v1/ai/sql`)

`POST /approvals/{approval_id}/execute`; `GET /executions`; `GET /executions/{id}`; `GET /executions/{id}/metadata`;
`GET /executions/{id}/export`. All authenticated and audited; execute is rate limited.

### New configuration and dependencies

New settings, in `.env.example` and `docker-compose.yml`: `AI_SQL_EXEC_RATE_LIMIT_PER_USER` (20/min),
`AI_SQL_EXEC_MAX_CONCURRENT_PER_USER` (2), `AI_SQL_EXEC_MAX_DURATION_SECONDS` (30), `AI_SQL_EXEC_MAX_RESPONSE_BYTES`
(5 MiB), `AI_SQL_EXEC_MAX_ROWS` (1000), `AI_SQL_EXEC_MAX_COLUMNS` (100), `AI_SQL_EXEC_MAX_CELL_LENGTH` (10000),
`AI_SQL_EXEC_MAX_NESTING_DEPTH` (5), `AI_SQL_EXEC_MAX_RESULT_BYTES` (2 MiB), `AI_SQL_EXEC_RESULT_RETENTION_MINUTES`
(60). No new dependencies.

### Commands executed and results (Module 12)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1107 passed, 1 skipped** (1025 before; 82 added; the skip is the opt-in live AI test) |
| `pytest -q tests/query_execution` | **82 passed** (40 unit tests, 42 PostgreSQL API, concurrency and boundary tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0009 → 0010`, no drift, back to `0009`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **257 passed** in 36 files (243 before; 14 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK |

Earlier tests updated (not weakened): the Module 10 and 11 "no execution endpoint" tests now allow exactly the one
approval-based execute path (no request body); the Module 11 permissions test expects `execution_available` for a
usable approval; migration head, structure and permission checks for 0010; table conventions for the new tables.

**Backend tests added**: approval lifecycle (expired, consumed, revoked, invalidated, other user, unknown), parallel
execution of one approval, concurrency limit, stale executions, database failure during authorization, every
connector failure category, URL too long, destination rejected, oversized response, exact normalization, withheld
columns, truncation, result security for other users and auditors, withholding after a permission change, SQL
visibility, export and formula injection, expiry, history filters, and no secrets in audit. Only
`httpx.MockTransport` is used.

**Frontend tests added**: running an approval by id only, no success shown before the server confirms it, empty
result, partial-result warning, outcome unknown, server errors, no run action without `ai.sql.execute`, SQL and
export shown only when permitted, history with status filter and links, auditor scope without links to others'
results, not-found detail, route protection, exact number and date formatting.

### Known limitations (Module 12)

- Delivery re-runs the full guard, so results are withheld when the connector is deactivated or the schema version
  changes after execution, even if permissions did not change.
- No administrator action resolves `outcome_unknown` executions; the path is the correlation id and a new validation.
- An approval consumed by the guard is spent if the connector is then unavailable.
- Results are kept only for the retention period; no long-term result storage.
- Rate limits and the stale sweep are per process (the concurrency limit is enforced in PostgreSQL).
- The company API must still enforce read-only access, least privilege, statement timeouts and its own data
  authorization (docs/QUERY_EXECUTION.md section 11).

## Module 11: what was implemented

References: [docs/SQL_SECURITY.md](docs/SQL_SECURITY.md), ARCHITECTURE.md section 12, README "SQL security guard".

**Nothing executes from a client.** There is no public endpoint that accepts SQL and no execute endpoint. The guard
approves the exact SQL; `SQLExecutionGuard` (internal, for Module 12) is the only way an approval becomes a trusted
connector request.

- **Package** `backend/app/ai/sql_security/`: `parsers/`, `validators/`, `policies/`, `rewriters/`, `approvals/`,
  `services/`, `schemas/`; tests in `backend/tests/sql_security/`.
- **17-step pipeline**: persisted generation, ownership, schema access, current schema version, integrity hash,
  SQLGlot parse in the dialect, full AST allowlist inspection (every CTE, subquery and branch), single SELECT,
  registry-resolved tables and columns, registered joins, function allowlist, fresh Module 04 authorization (no
  cache), row-level restrictions, complexity, result limit, structured decision, then a short-lived approval bound
  to the exact rewritten SQL after it is re-parsed and re-validated.
- **`SQLSecurityValidationResult`** with `validation_id`, `generation_id`, `approved`, `status` (`approved`,
  `rejected`, `clarification_required`, `validation_failed`, `approval_expired`), `validation_errors`, `warnings`,
  `referenced_tables`, `referenced_columns`, `detected_functions`, `applied_row_restrictions`, `schema_version`,
  `permission_version`, `query_hash`, `validated_at`. Safe user messages; internal reasons only for
  `ai.sql.security.audit`; inaccessible names are never revealed.
- **Statement rules**: rejects DML, DDL, DCL, TCL, EXEC/CALL, dynamic SQL, `SELECT INTO`, locking and hints,
  table-valued functions, `VALUES`, `LATERAL`, system catalogs, comments, stacked statements, recursive CTEs, CTE
  shadowing, `SELECT *`, CROSS/NATURAL/USING joins; window functions and set operations only when enabled.
- **Row-level security** from the Module 04 DSL (conditions and and/or/not groups) compiled to SQLGlot expressions
  and applied by wrapping every restricted table reference in a filtered derived table, so it holds in CTEs,
  subqueries, joins and UNION branches; verified after re-parse; unenforceable filters reject the query.
- **Approvals** (`sql_execution_approvals`): exact SQL and SHA-256 bound to user, connector, schema source and
  version, permission version and fingerprint; 5-minute TTL; single use; DB trigger makes bound fields immutable and
  restricts transitions. Re-validation supersedes the previous approval.
- **Execution boundary**: the guard locks the approval, checks binding and expiry, re-runs the full pipeline (any
  change invalidates it), consumes it and seals a `ValidatedQueryRequest` (issuer `sql_security_guard`, approval id,
  generation id, SQL hash, expiry). `ConnectorService.execute` verifies the seal and hash and claims the approval for
  that exact request before HTTPX; replays and concurrent attempts are refused.
- **Audit**: `sql_security_events` (validation, approval created, superseded, revoked, expired, invalidated,
  execution authorized, rejected, claimed) with ids, hashes and codes, never SQL text.
- **Frontend**: a **Security validation** panel in the SQL generation result: Validate SQL, server-reported status
  (Awaiting validation, Approved, Rejected, Validation failed, Approval expired, Revoked, Approval invalidated),
  summary, errors, warnings, row restrictions, approved SQL (with SQL view), expiry, schema version, validation time,
  query fingerprint and Revoke approval. No Execute control.

### Tables

`sql_security_validations`, `sql_execution_approvals`, `sql_security_events`.

### Migrations

`0009_create_sql_security_tables` (`2026_11_27_0009_create_sql_security_tables.py`): creates the three tables with
checks, foreign keys and indexes; adds the append-only trigger on validations and the immutability/transition trigger
on approvals; inserts `ai.sql.validate` and `ai.sql.security.audit`, grants both to Administrator and bumps the
authorization revision. `downgrade()` removes all of this.

### API endpoints (under `/api/v1`)

`POST /ai/sql/generations/{id}/validate`; `GET /ai/sql/generations/{id}/validation`; `GET /ai/sql/validations/{id}`;
`GET /ai/sql/approvals/{id}`; `POST /ai/sql/approvals/{id}/revoke`. All authenticated, rate limited and audited. No
execution endpoint.

### New configuration and dependencies

New settings, in `.env.example` and `docker-compose.yml`: `AI_SQL_VALIDATION_RATE_LIMIT_PER_USER` (30/min),
`AI_SQL_APPROVAL_TTL_SECONDS` (300), `AI_SQL_GUARD_MAX_SQL_LENGTH` (20000), `AI_SQL_GUARD_MAX_JOINS` (6),
`AI_SQL_GUARD_MAX_TABLES` (8), `AI_SQL_GUARD_MAX_NESTING_DEPTH` (3), `AI_SQL_GUARD_MAX_CTES` (5),
`AI_SQL_GUARD_MAX_SUBQUERIES` (6), `AI_SQL_GUARD_MAX_EXPRESSIONS` (600), `AI_SQL_GUARD_MAX_RESULT_ROWS` (1000),
`AI_SQL_GUARD_MAX_EXECUTION_SECONDS` (30), `AI_SQL_GUARD_ALLOW_WINDOW_FUNCTIONS` (false),
`AI_SQL_GUARD_ALLOW_SET_OPERATIONS` (false), `AI_SQL_GUARD_ALLOW_CROSS_SCHEMA` (false),
`AI_SQL_GUARD_ALLOWED_NAMESPACES`, `AI_SQL_GUARD_EXTRA_FUNCTIONS`, `AI_SQL_GUARD_APPROVED_JOINS` (empty). No new
dependencies (SQLGlot 30.35.0 from Module 10).

### Commands executed and results (Module 11)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **1025 passed, 1 skipped** (884 before; 141 added; the skip is the opt-in live AI test) |
| `pytest -q tests/sql_security` | **141 passed** (103 pure unit tests, 38 PostgreSQL API and boundary tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0008 → 0009`, no drift, back to `0008`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **243 passed** in 35 files (233 before; 10 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK |

Earlier tests updated (not weakened): migration head and structure checks for 0009, table conventions for the new
tables, the Module 07 issuer test (the guard issuer is now permitted but must carry its binding), and the Module 10
"no execution endpoint" test (the allowed path list includes the five Module 11 paths, still none executes).

**Backend tests added**: see docs/SQL_SECURITY.md section 11 (statements, schema, permissions, RLS, functions,
complexity, approvals, connector boundary). Only `httpx.MockTransport` is used; no real database or company API.

**Frontend tests added**: awaiting state, approval only from the server's answer (no SQL sent), rejection with safe
errors, validation failure, warnings, expired approval, revoke, hidden SQL, auditor reasons, server errors, and no
validate action without `ai.sql.validate`; no Execute control in any state.

### Known limitations (Module 11)

- No execution workflow yet: Module 12 will call `SQLExecutionGuard.execute`. The UI cannot run approvals.
  (Status now: implemented in Module 12.)
- Structural complexity limits only; the company API must enforce its own statement timeout and resource limits
  (read-only account, row and size limits).
- Row filters only on the restricted table's own columns; cross-table policies reject the query. Derived-table
  wrapping may change query plans on some databases.
- Joins only through registered relationships or `AI_SQL_GUARD_APPROVED_JOINS`; non-equality joins are rejected.
- The function allowlist is deliberately small; extend it per dialect after review.
- Expired approvals are marked when read or used; there is no background sweep. Rate limits are per process.

## Module 10: what was implemented

References: [docs/SQL_GENERATION.md](docs/SQL_GENERATION.md), ARCHITECTURE.md section 11, README "SQL generation".

**Generated SQL is untrusted and cannot be executed directly.** Nothing in this module executes SQL, calls the
company GET API or approves a query. Every result is `awaiting_security_validation`.

- **SQL generation module** (`backend/app/ai/sql_generation/`): `schemas/`, `services/`, `prompts/`, `dialects/`,
  `context/`, `normalizers/`, `validators/`; tests in `backend/tests/sql_generation/`. It reuses Module 08's
  `LLMService`, Module 09's `BusinessIntent`, schema context, permission view, terminology service, strict JSON
  extraction and executable-content checks, Module 06's registry and Module 04's permission engine.
- **Intents are loaded, not trusted.** Module 09 now stores each validated intent in `business_intents` (owned by
  the asking user). `POST /ai/sql/generate` takes only `intent_id` and `schema_source_id`; the intent must be
  understood, recent (`AI_SQL_INTENT_MAX_AGE_MINUTES`), for the same schema and schema version.
- **Dialects.** PostgreSQL, MySQL/MariaDB and SQL Server through SQLGlot, each with its quoting, literal,
  pagination and date conventions. Other database types are refused (`SQL_DIALECT_UNSUPPORTED`) before any model
  call. Mixed-dialect syntax (`LIMIT` in T-SQL, `TOP` elsewhere, wrong quoting) is rejected, not rewritten.
- **Context builder.** Intent tables plus registered join paths through permitted tables (bounded), visible columns
  only with types, keys and descriptions, relationships, relevant business terms with calculation rules, and the
  user's permission context (allowed columns, operations, row restrictions, data scope) as guidance. No
  credentials, connector details or inaccessible metadata.
- **Versioned prompt** `sql-generation-v1` with the 16 required rules; structured JSON output only.
- **`SQLGenerationResult`** (strict): id, status (`generated`, `clarification_required`, `generation_failed`), SQL
  (only when generated and the user may view SQL), dialect, parsed referenced tables/columns, joins with
  registered-relationship flags, assumptions, explanation, clarification, permission notes, model, provider,
  schema version, validation status and issues, failure category, attempts, prompt version, SHA-256 fingerprint,
  `security_status`, `trust_level: untrusted`, `is_executable: false`.
- **Preliminary SQLGlot validation:** parses in the dialect, exactly one SELECT statement, rejects INSERT, UPDATE,
  DELETE, DROP, ALTER, CREATE, TRUNCATE, GRANT, REVOKE, MERGE, EXEC/CALL, dynamic SQL and dangerous functions, SELECT
  INTO, locking, transactions, system catalogs and comments; tables must be supplied `schema.table`; columns resolved
  by SQLGlot's qualifier against visible columns (unknown, hidden or ambiguous fail); no `SELECT *`; joins must follow
  registered relationships; aggregation and grouping checks; bounded row limits; the intent's filters, time range,
  metrics and dimensions must appear. The model's own reference lists are checked but never trusted.
- **Bounded regeneration:** up to `AI_SQL_MAX_REGENERATIONS` with backend-written feedback; same intent, same
  context, never for unsafe SQL; then a controlled `generation_failed`. Manual regeneration is limited per intent.
- **Permission-aware:** the engine re-authorizes the intent before the model call and the parsed SQL after it;
  revoked access ends with `permission_denied` and no model call. SQL text is shown only with `allow_sql_view`.
- **Persistence and audit:** `sql_generations` (untrusted artifact, constraints pin untrusted status) and
  `sql_generation_events` (ids, provider, model, latency, retries, validation outcome, failure category; no SQL,
  question or prompt). Log event `ai.sql_generation.completed`; Module 08 usage under `sql_generation`.
- **Frontend.** **Administration → SQL generation** (`/admin/sql-generation`): question summary, status
  "Generated — Awaiting Security Validation", highlighted SQL with Copy (only with SQL view permission), dialect,
  tables, columns, joins, assumptions, permission notes, validation issues, Regenerate SQL, View generation details.
  No Execute button.

### Tables

`business_intents`, `sql_generations`, `sql_generation_events`.

### Migrations

`0008_create_sql_generation_tables` (`2026_11_27_0008_create_sql_generation_tables.py`): creates the three tables with
their checks, foreign keys and indexes; inserts `ai.sql.generate`, grants it to Administrator and bumps the
authorization revision. `downgrade()` removes all of this.

### API endpoints (under `/api/v1`, permission `ai.sql.generate`)

`POST /ai/sql/generate`; `GET /ai/sql/generations/{generation_id}`; `POST /ai/sql/generations/{generation_id}/regenerate`.
No execution endpoint.

### New configuration and dependencies

New settings, in `.env.example` and `docker-compose.yml`: `AI_SQL_RATE_LIMIT_PER_USER` (10/min),
`AI_SQL_MAX_REGENERATIONS` (2), `AI_SQL_MAX_MANUAL_REGENERATIONS` (3), `AI_SQL_MAX_OUTPUT_TOKENS` (1500),
`AI_SQL_MAX_SCHEMA_TABLES` (8), `AI_SQL_MAX_ROW_LIMIT` (1000), `AI_SQL_INTENT_MAX_AGE_MINUTES` (60). New runtime
dependency: `sqlglot==30.35.0` (pure Python, installed by the backend image's `pip install -r requirements.txt`).

### Commands executed and results (Module 10)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **884 passed, 1 skipped** (791 before; 93 added, migration/convention tests updated for the new tables, permission and head; the skip is the opt-in live test) |
| `pytest -q tests/sql_generation` | **93 passed** (67 pure unit tests, 26 API tests) |
| `pytest -q` without a test database | 495 passed, 390 skipped |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0007 → 0008`, no drift, back to `0007`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **233 passed** in 34 files (224 before; 9 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK, `SqlGenerationPage` lazy-loaded (14.6 kB) |

**Backend tests added:** metric aggregation, filtering, grouping, sorting, ranking, time ranges and trend
truncation, CTEs, registered joins, PostgreSQL, MySQL and SQL Server generation (and API runs for each), mixed
dialect syntax, unknown and restricted tables (same generic feedback), unknown, hidden and ambiguous columns,
invalid syntax, multiple statements, every rejected statement type, procedures and dynamic SQL, `SELECT *`, joins,
aggregation and grouping, row limits, intent coverage, unsupported dialects, context contents (no restricted
fields or secrets, join paths, row restrictions), strict output contract and malformed JSON, SQL in prose,
declared unauthorized columns, permission revocation before the model call, clarification, regeneration with
feedback and its limits, manual regeneration limits, schema version preservation, mismatched, expired and changed
intents, client-supplied intents refused, persistence, audit rows without SQL, SQL visibility, ownership, rate
limits, provider timeout and failure, authentication and permission, and no execution endpoint. All model replies
are mocked; no NVIDIA key is needed.

**Frontend tests added:** generation request by intent id, result rendering, SQL syntax display, assumptions, joins,
tables and columns, clarification response, no generation when the question needs clarification, failures with
validation issues, regeneration and its limit, generation details, copy only with SQL view permission, loading and
error states, input validation, route guard, and the "Generated — Awaiting Security Validation" status with no
Execute action.

### Known limitations (Module 10)

- Preliminary validation is not the security guard: it does not enforce row-level restrictions (they are given to
  the model and reported), has no function allowlist (only a denylist of dangerous functions), no cost or complexity
  limits and no literal-type checks. Module 11 must re-parse and enforce all of these and approve the exact SQL
  (`sql_sha256`).
- Join checks cover equality conditions between registered tables; joins through CTEs or subqueries are checked only
  within their own scope. Coverage checks confirm the intent's columns appear, not that the computation is right.
- `business_intents` stores the user's own question text (needed for the question summary). It is readable only by
  that user through the API; there is no retention job yet.
- The SQL text is hidden unless a data permission sets `allow_sql_view`; administrators must enable it per policy to
  see SQL in the preview.
- No live NVIDIA call was made here (no key). Real models may need prompt tuning; the SQL generation page is the way
  to check with a real key.
- Rate limits are per backend process, like the other limits.

## Module 09: what was implemented

References: [docs/QUESTION_UNDERSTANDING.md](docs/QUESTION_UNDERSTANDING.md), ARCHITECTURE.md section 10, README
"Question understanding".

- **Understanding module** (`backend/app/ai/understanding/`): `schemas/`, `services/`, `prompts/`, `validators/`,
  `normalizers/`; tests in `backend/tests/understanding/`. It reuses Module 08's `LLMService`, Module 06's schema
  registry and Module 04's authorization engine; nothing is duplicated.
- **BusinessIntent** (strict Pydantic): request info (intent id, original and normalized question, intent type,
  confidence, clarification flag, schema source and version), data requirements (metrics, dimensions, attributes,
  candidate tables and columns), filters, time context (resolved range, comparison period, granularity, date
  column), aggregation (type, grouping, sorting, limit), interpretation fields (business context, assumptions,
  ambiguities, clarification question) and a permission context that is explicitly not an authorization token.
- **Intent types**: `metric_lookup`, `aggregation`, `comparison`, `trend_analysis`, `ranking`, `filtering`,
  `distribution`, `detail_lookup`, `unknown`. No hard-coded questions.
- **Schema-aware understanding.** Deterministic keyword relevance selection over permitted tables only (replaceable
  `SchemaRelevanceSelector`, no vector database or RAG), related tables kept for join paths, schema version
  preserved. Unknown tables and columns are rejected.
- **Business terminology.** `business_terms` model, service and API (name, description, kind, synonyms, schema
  source, related tables and columns validated against the registry, default aggregation, guidance, active status,
  stale-reference reporting). Matching prefers longer phrases; a shared synonym makes the AI ask. Undefined concepts
  are never mapped.
- **Time.** Deterministic resolution of today, yesterday, this/last week, month, quarter and year, last N
  days/weeks/months/years, named months, quarters and years, explicit ranges and comparison periods; half-open
  ranges, ISO weeks, calendar vs rolling, year transitions, leap years, original expression preserved. Business
  timezone: `business.timezone` setting (admin-editable, validated) → `BUSINESS_TIMEZONE` → `UTC`.
- **Clarification engine.** Priority rules (ambiguous term, missing definition, comparison without period, ranking
  without measure, unclear request, model's own question when the backend cannot answer it); one question at a
  time with a stable key; answered keys are never asked again; original question preserved; no conversation memory.
- **Permissions.** The prompt contains only permitted tables and columns (no policies or row filters). No data
  access or a term on restricted data ends before the model call. Restricted references in the model's output are
  blocking and reported generically. The final intent is re-authorized with the permission engine. Row filters and
  export flags are preserved in the permission context.
- **Strict output validation.** Strict JSON extraction, strict schema (types, enums, ranges, unknown fields),
  executable-content detection (SQL, comments, SQL functions, code, templates, markup, tool and injection phrases)
  in every text field, semantic validation (identifiers, term columns, aggregations by column type, filter operators
  and values, granularity, dates, sort targets, time expression present in the question), at most
  `AI_UNDERSTAND_MAX_CORRECTIONS` correction turns, never for unsafe or restricted output. Invalid output is never
  used.
- **Module 08 change (additive):** `LLMService.generate()` accepts `response_format="json_object"`; the
  OpenAI-compatible adapter sends `response_format: {"type": "json_object"}` only when `AI_JSON_RESPONSE_FORMAT=true`.
  Default behaviour is unchanged.
- **Observability.** `question_understanding_events` (request id, intent id, user, schema source and version,
  provider, model, latency, attempts, intent type, confidence, status, clarification, validation outcome, error
  category; never the question text, prompt, output, credentials or policies) and the log event
  `ai.understanding.completed`. Model calls are also in `ai_usage_records` (`question_understanding`).
- **Frontend.** **Administration → Business terms** (`/admin/business-terms`): list, search, schema/kind/status
  filters, stale-field warnings, create/edit dialog with fields chosen from the registered schema, synonyms,
  aggregation and guidance, activate/deactivate, delete; controls shown only with `business_term.manage`.
  **Administration → Question preview** (`/admin/question-preview`): schema and question, status, intent, metrics,
  dimensions, filters, time, sorting, assumptions, ambiguities, clarification (mark as answered), validation issues,
  permission status, diagnostics, business timezone (editable with `settings:manage`).

### Tables

`business_terms`, `question_understanding_events`.

### Migrations

`0007_create_business_terms_and_question_understanding`
(`2026_11_26_0007_create_business_terms_and_question_understanding.py`): creates both tables, their checks and
indexes (unique live term name per schema, case-insensitive); inserts `ai.question.understand`,
`ai.question.preview`, `business_term.read`, `business_term.manage`, grants them to Administrator and bumps the
authorization revision. `downgrade()` removes all of this.

### API endpoints (under `/api/v1`)

`POST /ai/understand` (`ai.question.understand`); `POST /ai/understand/preview` (`ai.question.preview`);
`GET /ai/understand/options` (either); `GET /business-terms`, `GET /business-terms/{id}` (`business_term.read`);
`GET /business-terms/schema-fields`, `POST /business-terms`, `PATCH /business-terms/{id}`,
`DELETE /business-terms/{id}` (`business_term.manage`). The setting `business.timezone` uses the existing settings
API and is validated.

### New configuration and dependencies

New settings, in `.env.example` (with notes) and `docker-compose.yml`: `BUSINESS_TIMEZONE` (default `UTC`),
`AI_UNDERSTAND_RATE_LIMIT_PER_USER` (20 per minute), `AI_UNDERSTAND_MAX_SCHEMA_TABLES` (12),
`AI_UNDERSTAND_MAX_CORRECTIONS` (1), `AI_UNDERSTAND_MAX_OUTPUT_TOKENS` (1500), `AI_JSON_RESPONSE_FORMAT` (false). New
runtime dependency: `tzdata==2026.6` (IANA timezone data for `zoneinfo`, independent of the OS image).

### Commands executed and results (Module 09)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **791 passed, 1 skipped** (677 before; 114 added, 3 updated for the new tables, permissions and migration head; the skip is the opt-in live test) |
| `pytest -q tests/understanding` | **114 passed** |
| `pytest -q` without a test database | 428 passed, 364 skipped (database tests and the live test) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0006 → 0007`, no drift, back to `0006`, up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **224 passed** in 33 files (209 before; 15 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK, both pages lazy-loaded |

**Backend tests added:** time resolution (every expression, boundaries, ISO weeks, year transitions, leap years,
rolling clamps, comparisons, timezones), strict parsing and executable-content detection, semantic validation
(unknown tables, columns and terms, restricted fields, filters, aggregations, time, sorting, term columns),
relevance selection, term matching and ambiguity, permission view, prompt contents (no denied columns, policies or
row filters), clarification rules (one at a time, never repeated), and the API end to end with a mocked provider:
metric lookup, aggregation, comparison, trend, ranking, filtering and detail lookup, clarification, access denial before and after the model, unsafe output, malformed JSON with
correction, correction limit, provider timeout and failures, rate limiting, preview diagnostics, audit rows without
question text, business timezone setting, JSON mode, terms CRUD, conflicts, stale references and permissions. No
live model call is needed or made.

**Frontend tests added:** term list, search and filters, create with schema field association, server validation
messages on edit, activate/deactivate and delete, permission-based controls, loading/empty/error states, route
guard; preview submission and intent rendering, clarification rendering and "mark as answered", access denied and
validation issues, client validation and API errors, options loading/empty/error, timezone editing and read-only
view, route guard.

### Known limitations (Module 09)

- No live NVIDIA call was made (no key in this environment). Real models may need prompt tuning; the preview page
  and `pytest -m live_ai` (Module 08) are the way to check with a real key.
- Relevance selection is keyword based; synonyms of table names that appear nowhere in the schema or terms are not
  understood until a business term defines them.
- Clarification is one round per request: the client resends the question with the answered keys or a rephrased
  question. Free-text answers are not merged into the question (no conversation memory, by design).
- Time expressions are limited to the documented kinds (no fiscal years, "week to date" or relative weekdays).
- The interpretation rate limit is per backend process, like the other limits.
- The intent is not yet consumed by anything: SQL generation is a later module.

## Module 08: what was implemented

References: [docs/AI_PROVIDERS.md](docs/AI_PROVIDERS.md), ARCHITECTURE.md section 9, README "AI provider".

- **AI module** (`backend/app/ai/`): `config/`, `exceptions/`, `schemas/`, `providers/`, `services/`,
  `dependencies/`. Tests in `backend/tests/ai/`.
- **Provider interface.** `LLMProvider` with `generate()` and `health_check()`. Implementations:
  `OpenAICompatibleProvider` (HTTPX, `POST /chat/completions`, `GET /models`, no SDK) and `NvidiaProvider` (the same
  adapter with NVIDIA's name). A registry maps names to classes. One pooled `httpx.AsyncClient` per process, created
  in the lifespan, shared by all providers (no redirects, TLS verified).
- **Configuration.** The existing `Settings` gained `AI_PROVIDER`, `OPENAI_COMPATIBLE_*` and `AI_*` generation and
  retry settings next to the existing `NVIDIA_*` ones (validated: https URLs, model-name format, single-line keys,
  production refuses http). `ProviderConfigService` builds one `ProviderConfig` per provider (name, model, base URL,
  credential reference, temperature, max output tokens, timeout, active flag, missing settings). Keys stay in the
  environment as `SecretStr`: never in the database, responses, reprs or logs. Without a key the app starts and the
  provider reports "not configured".
- **Typed models.** `LLMMessage`, `LLMGenerationRequest` (role, count, length, total size, temperature, max tokens,
  model override and metadata validation), `LLMGenerationResponse` (content, provider, model, finish reason, input,
  output and total tokens when reported, latency, request id, attempts).
- **`LLMService`.** Selects the active provider, validates, applies defaults and the max-token ceiling, releases the
  request's database read transaction before the network call, retries only transient failures (connection never
  established, 429, 502, 503) with bounded exponential backoff and `Retry-After` support, normalises responses,
  records latency and usage, and supports health checks.
- **Errors.** `ProviderConfigurationError`, `ProviderAuthenticationError`, `ProviderRateLimitError`,
  `ProviderTimeoutError`, `ProviderConnectionError`, `ProviderResponseError`, `ProviderUnavailableError`, all
  `AppError`s with fixed messages. Provider bodies are never returned or logged.
- **Usage tracking.** `UsageService` writes `ai_usage_records` (reported tokens only, never estimated, no costs).
  Provider tests are also audited as `ai_provider_tested` in the existing audit trail.
- **Observability.** `app.ai` structured events (`ai.request.started/retry/completed/failed/rate_limited`,
  `ai.provider.http_error`, `ai.provider.health`, ...) with HTTP and LLM request ids; no prompts, answers or keys.
- **Administration API** with three new delegable system permissions (`ai.provider.read`, `ai.provider.test`,
  `ai.usage.read`). The provider test sends a fixed prompt, reads no body and is rate-limited per user.
- **Frontend.** **Administration → AI provider** (`/admin/ai`): configuration (key shown only as "Set on server,
  hidden"), health with "Check health", connection test with result, latency and reported usage, and a usage table
  with totals. Each part is shown only with its permission.

### Tables

`ai_usage_records`.

### Migrations

`0006_create_ai_usage_records` (`2026_11_26_0006_create_ai_usage_records.py`): creates the table, its checks and two
indexes; inserts the three `ai.*` permissions and grants them to Administrator; bumps the authorization revision.
`downgrade()` removes all of this.

### API endpoints (under `/api/v1`)

`GET /ai/providers`, `GET /ai/providers/active`, `GET /ai/providers/health` (`ai.provider.read`);
`POST /ai/providers/test` (`ai.provider.test`); `GET /ai/usage` (`ai.usage.read`).

### New configuration and dependencies

New settings, in `.env.example` (with notes) and `docker-compose.yml`: `AI_PROVIDER`,
`OPENAI_COMPATIBLE_API_KEY`, `OPENAI_COMPATIBLE_BASE_URL`, `OPENAI_COMPATIBLE_MODEL`, `AI_TEMPERATURE`,
`AI_MAX_OUTPUT_TOKENS`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_RETRIES`, `AI_RETRY_MAX_WAIT_SECONDS`,
`AI_TEST_RATE_LIMIT_PER_USER`. Existing: `NVIDIA_API_KEY`, `NVIDIA_BASE_URL`, `NVIDIA_MODEL`. No new dependencies
(HTTPX was already a runtime dependency).

### Commands executed and results (Module 08)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **677 passed, 1 skipped** (576 before; 101 added, 3 updated for the new table, permissions and migration head; the skip is the opt-in live test) |
| `pytest -q` without a test database | 348 passed, 330 skipped (database tests and the live test) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0005 → 0006`, no drift, back to `0005`, up again; also covered by `tests/database/test_migrations.py`) |
| `uvicorn app.main:app` with no NVIDIA settings | Starts; `/health` ok; log warns "AI provider is not configured" |
| `npx vitest run` | **209 passed** in 31 files (196 before; 13 added) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK, `AIProviderPage` lazy-loaded (11 kB) |
| Headless Chromium on the built app (API mocked) at 1280 px and 390 px | Page renders, test runs, no horizontal page overflow |

**Backend tests added:** provider interface and registry, NVIDIA and OpenAI-compatible adapters (request format,
roles, temperature, max tokens, model override), provider selection, missing key, invalid configuration, successful
generation, response normalisation, usage never invented, every HTTP error mapping, malformed and oversized
responses, timeouts, retry behaviour (bounded, backoff cap, `Retry-After`, no retry for authentication or ambiguous
timeouts), logs without keys or prompts, health checks, credential masking in every response, usage records and
totals, audit events, rate limiting, authentication and per-permission authorization. All provider HTTP is mocked;
no key is needed. `tests/ai/test_live_provider.py` is an opt-in live test (`OPSPILOT_LIVE_AI_TESTS=1 pytest -m live_ai`).

**Frontend tests added:** configuration display (and no key), not-configured guidance, health status and re-check,
unhealthy state, test interaction (no body sent), usage display only when reported, loading and failure states,
request refused, usage table and summary, empty usage, permission-based sections, route and navigation visibility.

### Known limitations (Module 08)

- Provider configuration is environment-only; changes need a backend restart. No database-stored provider configs.
- No streaming or tool calls; only the first choice is used. (Module 09 added opt-in JSON mode.)
- Reasoning models that return `content: null` are reported as malformed responses.
- The health check proves reachability and lists models; only the test prompt proves the key.
- The test-run rate limit is per backend process.
- No live call to NVIDIA was made in this environment (no key here); the live test is provided for the owner to run.

## Module 07: what was implemented

References: [docs/CONNECTORS.md](docs/CONNECTORS.md), ARCHITECTURE.md section 8, README "Company API connector".

- **Model and storage.**
  - `ExternalAPIConnector` (soft-deleted, in `app/models/connector.py`) stores everything needed to call the
    company's GET SQL endpoint, and is associated with one Module 06 schema source.
  - Database constraints enforce:
    - GET only;
    - encrypted credentials only (the `v1:` prefix), present exactly when the auth type needs them;
    - timeout ranges;
    - unique live names and endpoints;
    - at most one active connector per schema.
  - `ConnectorAuditEvent` is an append-only audit log.
- **Credential encryption.**
  - AES-256-GCM (`app/connectors/security/credentials.py`), with a random nonce per value and the connector id and
    purpose bound as associated data.
  - The key is the dedicated `CONNECTOR_ENCRYPTION_KEY`; startup refuses it if it equals `SECRET_KEY`.
  - Rotation uses `CONNECTOR_ENCRYPTION_PREVIOUS_KEYS` and `python -m app.cli rotate-connector-keys`.
  - A missing key gives a secure 503. There is no plaintext fallback.
  - Credentials are never returned, logged or prefilled; an omitted credential on update keeps the stored one.
- **HTTP client.**
  - One shared HTTPX `AsyncClient` per process, created and closed in the lifespan.
  - Pooled; connect, read and overall timeouts; streamed size limit.
  - Validates content type, status and JSON. Never follows redirects, ignores proxy environment variables and
    stores no cookies. TLS is always verified.
- **Request construction.**
  - Parameters are percent-encoded. The SQL is never truncated, and the method never switches to POST.
  - SQL over the length limit, or a URL over `CONNECTOR_MAX_URL_LENGTH`, is refused before anything is sent.
- **SSRF protection** (`app/connectors/security/destinations.py`), applied on every request:
  - HTTPS only in production, and a host allowlist that denies everything when empty;
  - DNS resolution in which every address must pass;
  - private networks only when approved, loopback only in development or test, and link-local, metadata and
    multicast addresses never;
  - IP pinning against DNS rebinding.
- **Response adapter.**
  - A configurable contract: an envelope with renamable fields, or a raw array. Field names are never guessed.
  - A strict shape: an empty result differs from every error, and `success:false` is always an error.
  - No values are fabricated. Only a sanitised error code is kept from the API's error.
- **Connection test.**
  - Uses the health endpoint if one is configured, otherwise the fixed `SELECT 1 AS opspilot_connection_test`.
  - The endpoint takes no body. Each step is reported, and the outcome is stored and audited.
- **Trusted execution boundary.**
  - `ValidatedQueryRequest` is sealed with HMAC by `ExecutionApprovalAuthority`, under a key that exists only in the
    running process.
  - Issuers are restricted, with fixed SQL per issuer, a 120 s expiry, and connector, schema and version matching.
  - `ConnectorService.execute()` is internal only and audits every attempt with an SQL fingerprint. No public
    endpoint accepts SQL.
- **Error categories.** 16 categories: configuration, encryption, destination, DNS, connection, TLS, timeout,
  authentication, redirect, HTTP status, response size, content type, malformed response, API-reported failure,
  request too large, and validation rejected.
- **Permissions.** `connector.read`, `create`, `update`, `delete`, `test` and `activate`. They are Module 04 system
  permissions (delegable), granted to Administrator by the migration. No role names in code.
- **Frontend.**
  - A Connectors list with search, status, authentication and last-test filters, and pagination.
  - A create and edit dialog:
    - masked secrets, never prefilled, with "empty keeps the stored value";
    - authentication-type fields and custom headers with a secret flag;
    - the server's approved hosts and encryption status;
    - a warning that SQL travels in the URL.
  - A Connector page with the masked configuration, connection status, the last error, a step-by-step test result,
    Activate/Deactivate, Edit, Delete with confirmation, and paginated activity.
  - Navigation item "Connectors" under Administration. Every action is shown only with its permission.

### Tables

`external_api_connectors`, `connector_audit_events`.

### Migrations

`0005_create_external_api_connector_tables` (`2026_11_26_0005_create_external_api_connector_tables.py`):

- creates both tables with their constraints and indexes;
- inserts the six `connector.*` permissions and grants them to the Administrator role;
- bumps the authorization revision.

`downgrade()` removes all of this again.

### API endpoints (under `/api/v1`)

`POST/GET /connectors`; `GET /connectors/environment`; `GET/PATCH/DELETE /connectors/{id}`;
`PATCH /connectors/{id}/status`; `POST /connectors/{id}/test`; `GET /connectors/{id}/health`;
`GET /connectors/{id}/audit`. Permissions per endpoint are listed in the README.

### New configuration and dependencies

New settings, all in `.env.example` (with key-generation instructions for Windows) and `docker-compose.yml`:

- `CONNECTOR_ENCRYPTION_KEY` (required to use connectors) and `CONNECTOR_ENCRYPTION_PREVIOUS_KEYS`;
- `CONNECTOR_ALLOWED_HOSTS` and `CONNECTOR_ALLOWED_PRIVATE_NETWORKS`;
- `CONNECTOR_ALLOW_HTTP` and `CONNECTOR_CA_BUNDLE`;
- `CONNECTOR_MAX_URL_LENGTH`, `CONNECTOR_MAX_RESPONSE_BYTES_LIMIT` and `CONNECTOR_MAX_TIMEOUT_SECONDS`;
- `CONNECTOR_POOL_MAX_CONNECTIONS` and `CONNECTOR_POOL_MAX_KEEPALIVE`.

New runtime dependencies:

- `httpx==0.28.1`, previously a dev dependency only;
- `cryptography==50.0.2`.

### Commands executed and results (Module 07)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **576 passed** (454 before; 122 added, 2 updated for the new tables and migration head) |
| `pytest -q` without a test database | 266 passed, 310 skipped (database tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (`0004 → 0005`, no drift, back to `0004`, and up again; also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **196 passed** in 30 files (178 before; 18 added in 2 new files) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK, connector pages lazy-loaded, no chunk-size warning |

**Backend tests added** (all HTTP mocked with `httpx.MockTransport` and a fake DNS resolver; no real network):

- **CRUD and storage:** create, read, list, filter, update and delete; masked responses; ciphertext at rest;
  credential retention on update; credential replacement; secret headers; reset of the test status when connection
  fields change.
- **Validation:** invalid configuration, duplicates, a missing encryption key, and wrong-key decryption.
- **Activation:** activation rules.
- **Connection test:**
  - the encoded request (`sql=SELECT%201%20AS%20opspilot_connection_test`), the pinned IP, the Host header and SNI;
  - the health endpoint;
  - every failure category: timeout, connection, TLS, 401/403, 5xx, redirect, content type, malformed JSON,
    `success:false`, too large, DNS, and SSRF rejections.
- **Records and access:** audit records without secrets or SQL; logs without secrets; every permission, including
  403s.
- **Execution boundary:** no endpoint accepts SQL; `execute()` rejects forged, tampered, expired, mismatched,
  oversize and inactive requests.
- **Key rotation:** the rotation CLI path.
- **52 unit tests** of the cipher, settings validation, the destination policy, query encoding, the client and the
  response adapter.

**Frontend tests added:**

- **List:** contents with no secret values; search, filters and pagination through the API; permission-based
  actions; loading, empty, error and 403 states.
- **Create form:** a masked key; validation before sending; bearer and custom-header fields; secret headers; server
  errors.
- **Detail page:** masked configuration; test success and failure with steps; the stored last error; server errors.
- **Editing:** no prefilled secrets; empty keeps the stored value; replacing a credential.
- **Actions:** activate, and delete with confirmation; permission-based actions; a missing connector.

Not run in Module 07: a native Windows run, Docker Compose (see Known issues), a call to a real company API, and a
browser walkthrough of the new pages.

### Known limitations

- **No query execution from the product yet.** `ConnectorService.execute()` exists and is tested, but the only
  permitted issuer is the connection test. The SQL generation and security guard modules will add theirs.
- **SQL in the URL** can be logged by the company's web servers and proxies, which OpsPilot cannot control. See
  docs/CONNECTORS.md section 7.
- **Network egress.** Application-level SSRF checks are not a substitute for an egress firewall in production.
- **One shared HTTP pool per process.** Pool limits are global, not per connector. The execution seal key is
  per process, so trusted requests cannot cross processes, by design.
- **Health** (`GET /connectors/{id}/health`) reports configuration checks and the last test. It does not call the
  company API; use **Test connection** for a live check.
- **Rotation** re-encrypts in one transaction. On a very large number of connectors, run it in a quiet period.
- **Lost key.** If the encryption key is lost, the stored credentials cannot be recovered and must be re-entered.

## Module 06 record

References: [docs/SCHEMA_IMPORT_FORMAT.md](docs/SCHEMA_IMPORT_FORMAT.md), ARCHITECTURE.md section 7, README
"Schema registry".

- **Models** (`app/models/schema_registry.py`): `SchemaSource`, `SchemaTable`, `SchemaColumn`, `SchemaRelationship`
  (soft-deleted, unique names among live rows, identifier, type and key check constraints) and the append-only
  `SchemaChangeEvent`.
- **Versioning**: every metadata change increases `schema_version` by one and records a summary and a field-level
  diff, with the actor. Reads never change the version; an import is one version.
- **Validation service** (`app/schema_registry/validation.py`), outside the routes: identifiers, the data-type
  vocabulary, duplicates, nullable primary keys, dangling, self-referencing, duplicate (either direction) and
  type-incompatible relationships, and size limits are errors; tables without columns or primary keys, foreign keys
  without relationships, relationships to non-key columns and inactive ends are warnings. A write is refused only for
  errors it introduces.
- **Referential protection**: tables and columns used by relationships cannot be deleted unless the relationships are
  deleted in the same transaction (`cascade_relationships=true`).
- **JSON import** with Pydantic validation (`extra="forbid"`), byte and nesting-depth limits, `create_only`, `merge`
  (only fields present) and `replace` (needs `confirm_replace`) strategies, dry-run preview with counts, changes,
  errors and warnings, optimistic `expected_schema_version`, one transaction. **Export** in the same format.
- **AI-ready representation** (`GET /schemas/{id}/representation`): structured, deterministic, active metadata only;
  sensitive columns excluded by default; no internal ids, timestamps or users. No prompts, embeddings or RAG.
- **Permissions**: `schema.read`, `schema.create`, `schema.update`, `schema.delete`, `schema.import`,
  `schema.export`, `schema.relationship.manage`, as Module 04 system permissions (delegable, granted to the
  Administrator role by the migration). No role names in code.
- **Policy catalog**: Module 04's `SchemaCatalog` is now implemented from the registry, so `database_data` policies
  naming unknown tables or columns, or comparing a column with a wrongly typed value, are rejected once tables are
  registered.
- **Frontend**: Schemas list (search, database-type and status filters, sort, pagination, real counts, register, edit,
  delete) and a Schema page with Overview, Tables (table explorer with PK, FK, sensitive and inactive markers; table
  and column forms), Relationships (form with client-side validation), Import / Export (file, local check, strategy,
  preview, confirmation, success and failure summaries, JSON download) and Schema History tabs. Navigation item
  "Schemas" under Administration, shown with `schema.read`; every action shown only with its permission.

### Tables

`schema_sources`, `schema_tables`, `schema_columns`, `schema_relationships`, `schema_change_events`.

### Migrations

`0004_create_schema_registry_tables` (`2026_11_26_0004_create_schema_registry_tables.py`): creates the five tables and
their constraints and indexes, inserts the seven `schema.*` permissions, grants them to the Administrator role and
bumps the authorization revision. `downgrade()` removes them again. Docker Compose applies it on start; elsewhere
run `alembic upgrade head`.

### API endpoints (under `/api/v1`)

`POST/GET /schemas`; `GET/PATCH/DELETE /schemas/{id}`; `POST/GET /schemas/{id}/tables`; `GET/PATCH/DELETE
/tables/{id}`; `POST/GET /tables/{id}/columns`; `PATCH/DELETE /columns/{id}`; `POST/GET /schemas/{id}/relationships`;
`PATCH/DELETE /relationships/{id}`; `POST /schemas/{id}/import`; `GET /schemas/{id}/export`, `/summary`, `/version`,
`/history`, `/outline`, `/representation`. Permissions per endpoint are listed in the README.

### Frontend pages and components

Pages `SchemasPage`, `SchemaDetailPage`; `features/schemas/` `OverviewTab`, `TablesTab`, `RelationshipsTab`
(+ `RelationshipFormDialog`), `ImportExportTab` (+ `ImportResultSummary`), `HistoryTab`, `components.tsx`
(`ColumnFlags`, `DatabaseTypeLabel`, `IssueList`, `MutationError`, `SchemaFormDialog`, `TableFormDialog`,
`ColumnFormDialog`), `hooks.ts`, `validation.ts`; `services/schemaService.ts`; `types/schemaRegistry.ts`. All built
from the Module 05 components.

### New configuration

`SCHEMA_IMPORT_MAX_BYTES` (5 MiB), `SCHEMA_IMPORT_MAX_DEPTH` (10), `SCHEMA_MAX_TABLES` (2000),
`SCHEMA_MAX_COLUMNS_PER_TABLE` (1000), `SCHEMA_MAX_RELATIONSHIPS` (5000), in `.env.example` and
`docker-compose.yml`. No new dependencies.

### Commands executed and results (Module 06)

| Command | Result |
| --- | --- |
| `pytest -q` with `TEST_DATABASE_URL` (PostgreSQL 16) | **454 passed** (364 before; 90 added, 4 updated for the new permissions, tables and migration head) |
| `pytest -q` without a test database | 214 passed, 240 skipped (database tests) |
| `alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `alembic upgrade head` | OK (also covered by `tests/database/test_migrations.py`) |
| `npx vitest run` | **178 passed** in 28 files (151 before; 27 added in 3 new files, 1 updated to allow dotted permission keys) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK; schema detail page 32 kB (9 kB gzip), schemas list page lazy-loaded; no chunk-size warning |

Backend tests added: source CRUD, search, filters, sorting, pagination and unique names; every permission, including
403s and delegation through a custom role; table, column and relationship CRUD and validation; referential
protection and cascade; soft deletes and re-registration; versioning (once per change, never on reads) and history
summaries; import strategies, dry runs, replace confirmation, version conflicts, rollback on failure, size, depth and
count limits, unknown fields, unsafe names and types, the documented example; export round trip; representation
contents, exclusions and filters; policy checks against registered schemas; 48 unit tests of the validator, importer
and data types. Frontend tests added: list rendering, search and filters, permission-based visibility, loading,
empty, error and 403 states, registering a schema, overview, table explorer indicators, column form validation,
delete with relationships, relationship form validation (pure and in the dialog), import preview, validation errors,
invalid files, confirmed replace import, history, missing schema.

Not run in Module 06: a native Windows run, Docker Compose (see Known issues), and a browser walkthrough of the new
pages.

### Known limitations

- **Metadata is entered or imported, not discovered.** OpsPilot does not connect to business databases, so it cannot
  detect drift between the registry and the real database.
- **Business glossary** is shown read-only in the web app and maintained through JSON import or `PATCH
  /schemas/{id}`.
- **Quoted identifiers** (names with spaces or punctuation) are not supported, by design.
- **Data types** come from a fixed vocabulary; a type outside it must be registered under a supported name.
- **Relationships** are between single columns; composite foreign keys are registered as one relationship per column
  pair.
- **Policy checks**: once any table is registered, `database_data` policies must name registered tables. Policies
  saved before registration are not re-checked; tables registered under several sources with the same name are
  accepted under any of them.
- **Client-side duplicate check** in the relationship form looks at up to 100 existing relationships; the server
  checks all of them.
- **History** is per schema; it is not yet shown in the Module 04 audit views.

## Module 05 record

### What was implemented

Reference: [docs/FRONTEND_DESIGN_SYSTEM.md](docs/FRONTEND_DESIGN_SYSTEM.md) and ARCHITECTURE.md section 6.

- **Design tokens** (`src/styles/tokens.css`, mirrored in `src/design/tokens.ts`): semantic colours (neutrals,
  lines, text, a restrained indigo accent, success/warning/danger/info), typography, font sizes and weights, spacing
  names, radius, shadows, breakpoints, motion and z-index layers. Tailwind's default palette is removed so only
  tokens can be used; every existing page was migrated off raw `stone-*`/`rose-*`/`white` classes.
- **Light and dark themes** with a "system" option (`ThemeProvider`, `ThemeToggle`, Appearance tab), applied before
  first paint by `public/theme-init.js`. Reduced-motion support is global.
- **Component library** (`src/components/ui/`): Button (5 variants, 5 sizes, loading) and ButtonLink, Input,
  Textarea, Select, PasswordInput, SearchInput, Checkbox, Switch, FormField (+ TextField, PasswordField,
  TextareaField), Card, PageHeader, SectionHeader, Divider, Stack, ResponsiveContainer, Breadcrumbs, Tabs,
  DropdownMenu, Badge, StatusIndicator, Alert, Toast, Tooltip, LoadingSpinner/Spinner, Skeleton, EmptyState,
  ErrorState, Dialog (Modal) and ConfirmDialog, Drawer, Table primitives, DataTable, Pagination, Avatar. Earlier
  duplicates (StatusBadge, per-page tables, empty states, pagination and search boxes, RBAC field classes) now use
  these.
- **Application shell** (`layouts/AppLayout` + `layouts/shell/`): branded sidebar with sections, active indicator,
  collapse to an icon rail (remembered), user profile and sign-out; mobile navigation drawer; sticky top bar with
  page title / breadcrumbs, theme picker and account menu; skip link; content inside error and loading boundaries.
  No notification area (nothing produces notifications yet).
- **Layouts**: public (`/reset-password`), authentication (`/login`, `/forgot-password`, with a product panel on
  large screens), application, and protected administration (`/admin/*`, with `/admin` sending users to the first
  administration page they may open).
- **Navigation registry** (`src/app/navigation.ts`): sections and items with permission keys; sidebar, drawer and
  the administration gate are derived from it. Breadcrumbs come from route `handle.crumb`.
- **Permission-aware UI**: items and actions are shown from `usePermissions()` (Module 04's
  `/authorization/me`), never from role names.
- **Authentication pages** polished on the new layouts; a branded session-check screen; sign-out now asks for
  confirmation (sidebar and account menu). Token handling, refresh, expiry notice and redirect rules are unchanged.
- **User management**: list with search, status filter, sort, pagination, avatars, responsive columns, skeleton,
  empty and error states with retry; create dialog; **edit dialog** (new, replaces the inline form);
  activate/deactivate with confirmation and toasts; security actions; role assignment (Module 04's access section).
  Roles and permissions lists use the same DataTable.
- **Your account** page reorganised into Profile, Security and Appearance tabs.
- **Tooling**: ESLint 9 (typescript-eslint, react-hooks 7, jsx-a11y, react-refresh) added with `npm run lint`;
  administration pages are lazy-loaded and vendor code is split into chunks (no more chunk-size warning).

#### New dependencies (frontend, dev only)

`eslint` 9.39.5, `@eslint/js` 9.39.5, `typescript-eslint` 8.74.0, `eslint-plugin-react-hooks` 7.1.1,
`eslint-plugin-react-refresh` 0.5.8, `eslint-plugin-jsx-a11y` 6.10.2, `globals` 17.14.0. No runtime dependencies were
added: React Hook Form and Zod were already present; Recharts is not needed until a module draws charts.

#### Commands executed and results (Module 05)

| Command | Result |
| --- | --- |
| `npx vitest run` | **151 passed** in 25 files (93 before; 58 added, 4 updated for the new shell) |
| `npx tsc -b` | OK, no errors |
| `npm run lint` | OK, 0 errors, 0 warnings |
| `npm run build` | OK; entry 74 kB (21 kB gzip), react 315 kB (99 kB gzip), data 153 kB (46 kB gzip), admin pages 1 to 19 kB each; no chunk-size warning |
| Headless Chromium (Playwright) against uvicorn + Vite + PostgreSQL 16 on a fresh database | Signed in as the administrator; home, users, roles, permissions, user detail, edit dialog, create-user validation, deactivate with toast, collapsed sidebar, dark theme, account menu, appearance tab at 1440×900; home, drawer, users, create dialog (bottom sheet), user detail, permission editor, roles and login at 390×844. No console errors other than the expected 401 from the session check before sign-in; no horizontal page overflow (one found and fixed: sr-only table text widened the page on phones). |

Tests added: Button variants, sizes, loading and links; FormField ARIA wiring; password reveal; search clear;
checkbox and switch; React Hook Form + Zod validation and disabled submission; Dialog focus trap, Escape, backdrop
and focus return; ConfirmDialog; Drawer; DropdownMenu keyboard and dismissal; Tooltip; Alert, StatusIndicator,
Badge, Spinner, EmptyState, ErrorState; Toast live regions and timing; DataTable loading/empty/error/rows;
Pagination; Tabs; Avatar initials; navigation registry filtering; sidebar permission filtering, active item,
breadcrumbs, navigation, collapse persistence, mobile drawer open/close/Escape; account menu and confirmed sign-out;
skip link; administration redirect and 403; theme default, switching, persistence and invalid values;
authentication, public and session-check layouts; user edit dialog and validation; deactivate toast.

Not run in Module 05: backend tests (no backend file changed; Module 04's results stand), a native Windows run,
Docker Compose, real screen readers, and cross-browser checks beyond Chromium.

#### Known limitations

- **The interface only decides what to show.** Hidden buttons and navigation are not authorization; the backend
  enforces every permission.
- **Notifications**: no notification area, because nothing produces notifications yet.
- **Theme preference** is per browser (localStorage), not stored on the account.
- **Fonts**: the Inter stack falls back to system fonts; no web font is bundled (no external requests).
- **Tooltips and menus** are positioned with CSS only (no collision detection); they are placed where they fit in
  the current layouts.
- **Narrow phones**: wide tables scroll horizontally inside their card; secondary columns are hidden below set
  breakpoints, and full details are on each record's page.
- **Accessibility** was checked with automated tests, jsx-a11y lint rules, keyboard walkthroughs in tests and a
  contrast calculation of the token pairs, not with an external audit or screen-reader testing.
- The UserAccessSection and policy builder (Module 04) were restyled through the tokens but keep their native
  inline selects.

## Module 04 record

### What was implemented

Backend
- **Models** (`app/models/rbac.py`): `roles`, `permissions` (structured JSONB `policy_definition`, `resource_type`,
  `action`, optional `expires_at`), `role_permissions`, `user_roles` (optional expiry), `user_permissions` (direct
  grant or deny, optional narrowing override, optional expiry), `rbac_audit_events`, `authorization_state`
  (policy revision). Soft deletes and revocation timestamps keep history; keys are unique among live rows.
- **Policy format and validator** (`app/authorization/policy.py`, [docs/PERMISSION_POLICY.md](docs/PERMISSION_POLICY.md)):
  versioned JSON, never code or SQL. Operators `equals`, `not_equals`, `in`, `not_in`, `greater_than`,
  `greater_than_or_equal`, `less_than`, `less_than_or_equal`, `between`, `is_null`, `is_not_null`; value types
  string, number, boolean, date, datetime; nested AND/OR groups with depth and size limits; detection of
  contradictions and duplicates; normalized storage. Schema-aware checks are behind a `SchemaCatalog` protocol
  (no schemas exist yet, so they are skipped).
- **Engine** (`app/authorization/engine.py`): deny by default; inactive users denied; expired, revoked and inactive
  grants ignored; direct denies remove permissions; deny policies always win; row-level and column-level
  restrictions returned as structured decisions, never SQL. Three queries resolve any number of users.
- **Cache** (`app/authorization/cache.py`): bounded per-process LRU validated against the database revision, which
  every RBAC change and user (de)activation or deletion increments in the same transaction.
- **System permissions**: `users:read/manage`, `settings:read/manage`, `roles:read/manage`,
  `permissions:read/manage`, `access:review/assign`. The `manage`/`assign` ones are reserved to the built-in
  Administrator role; administrators get no implicit data access. No CEO/Manager or other business role is built in.
- **Protections**: no self-assignment (except the installation superuser), administrator-only permissions cannot be
  delegated, system roles and permissions are immutable, the last administrator cannot be removed, roles in use
  cannot be deleted, every change is audited.
- **AI authorization context** (`GET /authorization/me/ai-context`, `AuthorizationEngine.ai_authorization_context`):
  the user's roles, permission keys, resources, tables, columns, row filters and flags, with no credentials, tokens,
  session data, email or system permissions; marked `is_authorization_token: false`.
- **CLI**: `python -m app.cli sync-permissions` restores the built-in permissions and Administrator role.

Frontend
- `PermissionsProvider` / `usePermissions()` (`hasPermission`, `canAccessResource`, `effectivePermissions`) backed by
  `GET /authorization/me`; navigation, route guards and buttons use it.
- Pages: Roles list, Role detail (permission editor with a review of changes), Permissions list, Permission
  create/edit with a form-based policy builder (tables, columns, operations, nested AND/OR row filters, deny rules,
  export/SQL flags), a server-validated review step with a plain-language summary and read-only JSON, and an access
  section on the User page (roles and direct grants/denials with expiry, effective access).

### Tables

`roles`, `permissions`, `role_permissions`, `user_roles`, `user_permissions`, `rbac_audit_events`,
`authorization_state`.

### Migrations

`0003_create_rbac_tables`: creates the tables above and seeds the ten system permissions, the Administrator role
holding them, and revision 1. Downgrade drops them.

### API endpoints (under `/api/v1`)

| Endpoint | Permission |
| --- | --- |
| `GET/POST /roles`, `GET/PATCH/DELETE /roles/{id}` | `roles:read` / `roles:manage` |
| `POST/PUT /roles/{id}/permissions`, `DELETE /roles/{id}/permissions/{permission_id}` | `roles:manage` |
| `GET/POST /permissions`, `GET/PATCH/DELETE /permissions/{id}` | `permissions:read` / `permissions:manage` |
| `POST /permissions/validate-policy` | `permissions:manage` |
| `GET /users/{id}/roles`, `/permissions`, `/effective-permissions` | `access:review` |
| `POST/DELETE /users/{id}/roles[/{role_id}]`, `POST/DELETE /users/{id}/permissions[/{permission_id}]` | `access:assign` |
| `GET /authorization/me`, `GET /authorization/me/ai-context` | signed in |
| `POST /authorization/check` | signed in (own access); `access:review` for another user |

### Frontend pages

`/admin/roles`, `/admin/roles/:roleId`, `/admin/permissions`, `/admin/permissions/new`,
`/admin/permissions/:permissionId`, and the access section on `/admin/users/:userId`.

### New configuration

`AUTHORIZATION_POLICY_MAX_DEPTH` (4), `AUTHORIZATION_POLICY_MAX_CONDITIONS` (50), `AUTHORIZATION_CACHE_SIZE` (1024).
No new dependencies.

### Commands executed and results (Module 04)

| Command | Result |
| --- | --- |
| `pytest` with `TEST_DATABASE_URL` (PostgreSQL 16) | **364 passed, 0 skipped** (55 s) |
| `pytest` without `TEST_DATABASE_URL` | **166 passed, 198 skipped** (skipped = the PostgreSQL tests) |
| `alembic upgrade head` on an empty database, `alembic check`, `alembic downgrade base`, `alembic upgrade head` | `0001 → 0002 → 0003`; `No new upgrade operations detected`; downgrade and re-upgrade clean |
| `python -m app.cli sync-permissions` after the migration | `0 change(s) made`; 10 system permissions, role `administrator`, revision 1 |
| `npx vitest run` | **93 passed** in 19 files |
| `npx tsc -b` | OK, no errors |
| `npm run build` | OK; JS 603 kB (178 kB gzip); Vite chunk-size warning as before |
| Headless Chromium against uvicorn + Vite on a fresh database | Signed in as the administrator; created a permission with an OR group through the builder; a contradictory filter was rejected with the server's message; created a role, added the permission after the review step; created a user, assigned the role; the user page showed the effective row filter |

Backend test coverage added:

| Area | File | Tests |
| --- | --- | --- |
| Policy validation: every operator and value type, groups, depth and size limits, contradictions, duplicates, normalisation, overrides | `tests/rbac/test_policy_validation.py` | 58 |
| Assignments and the engine: deny by default, explicit deny wins, expiry and revocation, inactive users/roles/permissions, row and column restrictions, multiple roles, self-assignment and escalation attempts, last administrator, 401/403 | `tests/rbac/test_assignments_and_authorization.py` | 31 |
| Roles and permissions API: CRUD, search, system protections, invalid policies, audit history | `tests/rbac/test_roles_and_permissions_api.py` | 13 |
| AI context content and exclusions, cache hits, bulk resolution, revision bumps, cache bounds | `tests/rbac/test_ai_context_and_cache.py` | 9 |
| Built-in catalog repair | `tests/rbac/test_system_catalog.py` | 3 |

Frontend tests added: policy builder model (6), roles list and creation (6), permission builder, review, server
errors and read-only views (7), role permission assignment (3), user role assignment and effective access (5),
`usePermissions` and navigation (4).

Not run in Module 04: a native Windows run, Docker Compose (the images are unchanged apart from application code),
load or penetration testing.

### Security limitations and known gaps

- **Data permissions are not enforced on data yet.** No query reaches business data until the SQL security pipeline
  exists; the engine returns structured decisions for that module to apply.
- **Table and column names are not checked against real schemas** until schema registration exists.
- **The UI decides only what to show.** Every request is authorized by the server.
- **`POST /authorization/check`** is a diagnostic endpoint; its answer is not a token and must not be trusted by clients.
- **The cache is per process**, but correctness does not depend on it (one revision lookup per decision).
- **Audit events** are readable per role and permission (history), but there is no global audit viewer or retention policy.
- **No approval workflow** for access changes, and no bulk assignment.
- The engine has been tested extensively but has had **no external security review**; this is not a
  production-readiness claim.

## Module 03 record

Backend
- **Passwords**: Argon2id (argon2-cffi, RFC 9106 low-memory profile: t=3, m=64 MiB, p=4), NFKC-normalised, never
  truncated (12 to 256 characters). Policy rejects common passwords, passwords made only of spaces, and passwords that
  are essentially the email, username or name. Hashing runs off the event loop; a dummy hash equalises timing for
  unknown accounts.
- **Sessions**: each sign-in creates a `user_sessions` row. Access tokens are HS256 JWTs (15 minutes; `iss`, `aud`,
  `typ`, `sub`, `sid`, `jti`) and every request re-checks the session and user in the database, so revocation and
  deactivation take effect immediately. Refresh tokens are 256-bit opaque values stored only as SHA-256 digests,
  rotated on every use under a row lock. Reuse of a rotated token revokes the session (theft detection), except within
  a 20-second grace window, which answers `409` so two tabs refreshing at once do not sign the user out. Idle expiry 7
  days, absolute expiry 30 days.
- **Transport and CSRF**: access token in the JSON body (kept in browser memory only); refresh token only in the
  `opspilot_refresh` cookie (`HttpOnly`, `SameSite=Strict`, `Path=/api/v1/auth`, `Secure` by default outside
  development/test; production refuses `AUTH_COOKIE_SECURE=false`). `/refresh` and `/logout` also require the
  `X-OpsPilot-CSRF: 1` header and an allowed `Origin`/`Referer`. Token responses are `Cache-Control: no-store`.
- **Brute-force protection**: progressive lockout after 5 consecutive failures (60 s, doubling, capped at 900 s, always
  expires); in-memory sliding-window rate limits per IP and per account on login, forgot/reset password and password
  change, per IP on refresh (`429` with `Retry-After`). Login failures are one generic message whether the account is
  missing, inactive, locked or the password is wrong.
- **Password reset**: single-use tokens (hash stored, 30 minutes, earlier ones invalidated). There is **no email
  delivery**: `forgot-password` always returns the same `202` message and hands the token to a pluggable notifier whose
  default sends nothing. Administrators can create a one-time reset link from the Users page (shown once, token in the
  URL fragment); this can be turned off with `PASSWORD_RESET_ADMIN_LINKS_ENABLED=false`. A reset or password change
  ends every session.
- **Authorization**: one dependency, `require_permission(Permission.X)`, backed by a replaceable
  `AuthorizationPolicy` (`get_authorization_policy` is the Module 04 extension point). Bootstrap policy: the
  installation administrator (`is_superuser`) has every permission; other users can sign in and manage their own
  account only. Permissions: `users:read`, `users:manage`, `settings:read`, `settings:manage`.
- **Account rules**: privileges are never assignable through the API (`is_superuser` is rejected by the schemas);
  the installation administrator and your own account cannot be deactivated or deleted; deactivation and deletion
  revoke all sessions and unused reset tokens; deletion is a soft delete, and the email/username become reusable.
- **Audit events**: `auth_events` rows written in the same transaction as the change (sign-in success/failure,
  refresh-token reuse, sign-out, sign-out everywhere, password change, reset requested/completed, account created/updated/activated/deactivated/deleted,
  sessions revoked, admin bootstrap). They never contain passwords or tokens. There is no API to read them yet.
- **Admin bootstrap**: `python -m app.cli create-admin` (interactive, hidden prompts, policy re-prompt) or
  `--no-input` with `OPSPILOT_ADMIN_EMAIL`, `OPSPILOT_ADMIN_FULL_NAME`, `OPSPILOT_ADMIN_PASSWORD`. Refuses once an
  administrator exists (PostgreSQL advisory lock against races); no default credentials; credentials are never
  logged or echoed. `python -m app.cli reset-password` is the documented recovery path. No HTTP endpoint can create
  an administrator.

Frontend
- `AuthSession` keeps the access token in memory only, restores the session on load through the refresh cookie,
  de-duplicates concurrent refreshes (one rotation), retries once after a `409`, and syncs sign-out across tabs
  (`BroadcastChannel`). The API client retries a request once after a `401`; there are no refresh loops.
- `AuthProvider`, route guards (`RequireAuth`, `RequirePermission`, `RedirectIfAuthenticated`), return to the
  requested page after sign-in, TanStack Query cache cleared on sign-out.
- Pages: sign in, forgot password, reset password, account (profile, change password, sign out everywhere), users
  list (search, status filter, sort, pagination, all kept in the URL), user detail (edit, activate, deactivate,
  revoke sessions, reset link, delete, active sessions), create-user dialog, 403 page.
- Forms use React Hook Form and Zod; destructive actions use a confirmation dialog.

### Tables

| Table | Purpose | Notable columns and constraints |
| --- | --- | --- |
| `users` | Accounts | `email`, `username` (nullable), `full_name`, `password_hash`, `is_active`, `is_superuser`, `is_verified`, `failed_login_attempts`, `locked_until`, `last_login_at`, `password_changed_at`, timestamps, `deleted_at`; partial unique indexes on live `email` and `lower(username)` |
| `user_sessions` | One row per signed-in browser | `user_id` FK, `refresh_token_hash` (unique), `expires_at`, `absolute_expires_at`, `last_used_at`, `rotated_at`, `revoked_at`, `revoked_reason`, optional `ip_address` / `user_agent` |
| `retired_refresh_tokens` | Rotated refresh token digests, for reuse detection | `session_id` FK (cascade), `token_hash` (unique), `retired_at` |
| `password_reset_tokens` | Single-use reset tokens | `user_id` FK, `token_hash` (unique), `expires_at`, `used_at`, `invalidated_at` |
| `auth_events` | Audit trail | `event_type`, `user_id`, `actor_user_id`, `ip_address`, `details jsonb`, `created_at` |

### Migrations

| Revision | File | Change |
| --- | --- | --- |
| `0001` | `backend/migrations/versions/2026_11_25_0001_create_application_settings.py` | Module 02, unchanged |
| `0002` | `backend/migrations/versions/2026_11_25_0002_create_authentication_tables.py` | Create the five tables above (downgrade drops them) |

### API endpoints

| Method and path | Auth | Result |
| --- | --- | --- |
| `POST /api/v1/auth/login` | none | `200` token + cookie, `401` generic, `429` |
| `POST /api/v1/auth/refresh` | cookie + CSRF | `200` rotated, `401`, `403` CSRF, `409` concurrent refresh, `429` |
| `POST /api/v1/auth/logout` | cookie + CSRF | `204`, cookie cleared |
| `POST /api/v1/auth/logout-all` | bearer | `204`, every session of the user ended |
| `GET /api/v1/auth/me` | bearer | `200` current user and permissions |
| `POST /api/v1/auth/change-password` | bearer | `200` new session (all others ended), `422` |
| `POST /api/v1/auth/forgot-password` | none | always `202` with the same message, `429` |
| `POST /api/v1/auth/reset-password` | none | `200`, `400` invalid/used/expired token, `422` policy |
| `GET /api/v1/users` | `users:read` | page; `q`, `status` (active/inactive/locked), `sort`, `order`, `offset`, `limit` |
| `POST /api/v1/users` | `users:manage` | `201`, `409` duplicate, `422` |
| `GET /api/v1/users/{id}` | `users:read` | `200` with active session count, `404` |
| `GET /api/v1/users/{id}/sessions` | `users:read` | active sessions |
| `PATCH /api/v1/users/{id}` | `users:manage` | email, username, name |
| `POST /api/v1/users/{id}/activate` / `deactivate` / `revoke-sessions` | `users:manage` | `409` for protected accounts |
| `POST /api/v1/users/{id}/password-reset` | `users:manage` | one-time link (`404` when admin links are disabled) |
| `DELETE /api/v1/users/{id}` | `users:manage` | `204` soft delete |
| `/api/v1/settings…` (Module 02) | `settings:read` / `settings:manage` | now `401` / `403` without them |

### New configuration

`ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS`, `SESSION_ABSOLUTE_MAX_DAYS`, `AUTH_COOKIE_SECURE`,
`AUTH_COOKIE_SAMESITE`, `AUTH_COOKIE_DOMAIN`, `AUTH_RECORD_CLIENT_METADATA`, `FRONTEND_BASE_URL`,
`PASSWORD_RESET_TOKEN_EXPIRE_MINUTES`, `PASSWORD_RESET_ADMIN_LINKS_ENABLED`, `LOGIN_MAX_FAILED_ATTEMPTS`,
`LOGIN_LOCKOUT_BASE_SECONDS`, `LOGIN_LOCKOUT_MAX_SECONDS`, `AUTH_RATE_LIMIT_*`, `AUTH_REFRESH_RATE_LIMIT_PER_IP`
(all documented in `.env.example` and passed through `docker-compose.yml`). CLI only: `OPSPILOT_ADMIN_EMAIL`,
`OPSPILOT_ADMIN_FULL_NAME`, `OPSPILOT_ADMIN_PASSWORD`. The `POSTGRES_*` Compose setup is unchanged.

### Dependencies

Backend: `argon2-cffi==25.1.0`, `PyJWT==2.15.1`, `email-validator==2.4.0`. Frontend: `react-hook-form@7.92.0`,
`zod@4.6.7`, `@hookform/resolvers@7.0.9`; dev: `@testing-library/user-event@14.6.13`.

### Commands executed and results (Module 03)

| Command | Result |
| --- | --- |
| `alembic revision --autogenerate` against the test database, tidied into `0002`; `alembic upgrade head`, `alembic check` | Tables and named constraints created; `No new upgrade operations detected` |
| `pytest` with `TEST_DATABASE_URL` (PostgreSQL 16) | **250 passed, 0 skipped** |
| `pytest` without `TEST_DATABASE_URL` | **106 passed, 144 skipped** (skipped = the PostgreSQL tests) |
| `npx vitest run` | **62 passed** in 13 files |
| `npx tsc -b` | OK, no errors |
| `npm run build` | OK; JS 534 kB (164 kB gzip); Vite warns that the chunk is over 500 kB |
| `docker compose up -d` (images built with the sandbox-only CA line, see Known issues) | db, backend, frontend **healthy**; log shows `Running upgrade 0001 -> 0002` |
| `docker compose exec backend python -m app.cli create-admin` | Hidden prompts, weak password re-prompted, administrator created |
| Same with `--no-input` and `OPSPILOT_ADMIN_*` (fresh volume); then a second run | Created; second run refused with "An installation administrator already exists" |
| `docker compose logs backend` searched for the passphrase | Not present |
| `curl` login through the Compose backend | `200`, `Set-Cookie: opspilot_refresh=…; HttpOnly; Path=/api/v1/auth; SameSite=strict`, CORS credentials headers |
| Headless Chromium on the Compose frontend (`:5173`) and on Vite + uvicorn | Redirect to sign-in and back to the requested page; create user; reload keeps the session; `localStorage` empty; refresh cookie not readable by script; deactivated user gets the generic failure; sign-out survives a reload |

Test coverage by area:

| Area | File | Tests |
| --- | --- | --- |
| Auth API: login, generic failures, lockout and expiry, rate limits, refresh rotation, reuse detection, concurrent refresh, CSRF and Origin, cookie flags, logout, logout-all, me, change password, forgot/reset password, no tokens in logs | `tests/auth/test_auth_api.py` | 35 |
| Users API: permissions (401/403), create/duplicates/validation, list search/filter/sort/pagination, update, activate/deactivate, protected accounts, revoke sessions, reset links, delete and reuse of email | `tests/auth/test_users_api.py` | 42 |
| Admin bootstrap: env and prompt, refuses a second admin, weak password, nothing logged | `tests/auth/test_bootstrap.py` | 4 |
| Password policy and hashing | `tests/test_passwords.py` | 11 |
| Tokens, JWT validation, rate limiter, authorization policy, email normalisation | `tests/test_auth_primitives.py` | 21 |
| Module 02 database tests (updated for the new tables and migration `0002`) | `tests/database/*` | 73 |
| Settings API (now authenticated) and Module 01 tests | `tests/test_settings_api.py`, `test_config.py`, `test_database_health.py`, `test_errors.py`, `test_logging.py`, `test_system.py` | 64 |
| Frontend: auth session, API client, guards, sign-in, reset pages, account, users list, user detail, app and Module 01 components | 13 files under `frontend/src` | 62 |

Not run in Module 03: a native Windows run (only Linux was available), real email delivery (none exists), and load
or penetration testing.

### Security limitations and known gaps

- **Rate limits are in memory and per process.** They reset on restart and are not shared between replicas; a
  multi-instance deployment needs a shared store (the `RateLimiter` protocol is the place to plug one in).
- **Client IP is the direct peer address.** Behind a reverse proxy every client shares the proxy's IP for rate limits
  and session metadata; trusted `X-Forwarded-For` handling is not implemented.
- **Common-password list is small and local** (no breached-password / HIBP lookup).
- **No email delivery.** Self-service "forgot password" sends nothing; users must ask an administrator for a reset
  link, and the administrator sees that link once and passes it on out of band.
- **No email verification flow**; `is_verified` is stored but not enforced.
- **No MFA**, no per-user session list for the user themselves (administrators can see and revoke sessions).
- **Audit events have no read API or retention policy** yet.
- **Bootstrap permissions only**: administrator or ordinary user. (Status now: replaced by Module 04's roles and permissions.)
- **Every authenticated request reads the session and user rows** (immediate revocation at the cost of one query).
- **Without `SECRET_KEY`** (development only) a random key is generated at each start, so access tokens stop working
  after a restart and browsers silently refresh. Production requires `SECRET_KEY`.
- **`SameSite=Strict` cookies need the frontend and API on the same site** (e.g. `localhost:5173` and `localhost:8000`,
  or `app.example.com` and `api.example.com`).
- **Bundle size**: the frontend JS is 534 kB minified (Vite chunk-size warning); route-level code splitting is not done.
- This is not a production-readiness claim: there has been no external security review, and HTTPS termination,
  secret management and backups are deployment concerns not covered here.

## Module 02 record

### What was implemented

- **Async SQLAlchemy 2.x** throughout the application (`AsyncEngine`, `AsyncSession`, psycopg 3 async), typed
  declarative models (`Mapped`, `mapped_column`) only. Same `DATABASE_URL` format as Module 01.
- **Database infrastructure** (`app/database/`): shared `Base` with naming conventions and a type map
  (`datetime` → `timestamptz`, `uuid.UUID` → `uuid`, `dict` → `jsonb`) and `eager_defaults`; one engine per process
  with a configurable pool (size, overflow, timeout, recycle, pre-ping, connect timeout, `hide_parameters`, UTC
  sessions); request-scoped sessions (rollback on failure, always closed); `transaction()` for service-owned
  commit/rollback that joins when nested; reusable `check_database` health check.
- **Model foundation** (`app/models/base_model.py`): `UUIDPrimaryKeyMixin` (UUID v4, plus `gen_random_uuid()`
  default), `TimestampMixin` (`created_at` / `updated_at`, timezone-aware UTC, auto-updated), opt-in
  `SoftDeleteMixin` (`deleted_at`, `mark_deleted`, `restore`).
- **Repository layer**: `BaseRepository[Model]` (get, list, paginate, count, exists, add, create, update, delete,
  hard_delete; bounded lists; never commits; soft-delete aware) and `ApplicationSettingRepository`.
- **Application settings**: model, Pydantic schemas, repository, service and API. Secret-like keys and JSON members
  are rejected and, as a second line of defence, redacted in responses.
- **Error handling**: database connectivity failures on any endpoint return `503 DATABASE_UNAVAILABLE` with a generic
  message; other database errors return the generic `500`. Logs record only the exception type and SQLSTATE.
  New `ConflictError` (409) and `InvalidInputError` (422).
- **Alembic**: models registered via `import app.models`, URL from settings or `config.attributes`, type and server
  default comparison, sequential revision ids, tidied script template, first migration `0001`.
- **Test database**: `docker-compose.test.yml` (separate project, own credentials, in-memory, loopback only),
  `TEST_DATABASE_URL` read from the environment or `.env`, with a guard that refuses non-`test` databases and the
  `DATABASE_URL` database.
- **Integration**: `/health/database` now uses the shared health check through a real session; Docker Compose passes
  the new pool settings; Module 01 endpoints, startup, frontend and Compose setup are unchanged.

#### Models and tables

| Model | Table | Columns |
| --- | --- | --- |
| `ApplicationSetting` | `application_settings` | `id uuid PK`, `key varchar(128) NOT NULL`, `value jsonb NOT NULL`, `description text NULL`, `created_at timestamptz NOT NULL`, `updated_at timestamptz NOT NULL` |

Constraints: `pk_application_settings`, `uq_application_settings_key` (also the lookup/ordering index),
`ck_application_settings_key_format`, `ck_application_settings_value_not_null`, `ck_application_settings_value_size`,
`ck_application_settings_description_length`. No foreign keys yet.

#### Migrations

| Revision | File | Change |
| --- | --- | --- |
| `0001` | `backend/migrations/versions/2026_11_25_0001_create_application_settings.py` | Create `application_settings` (downgrade drops it) |

#### API endpoints

| Method and path | Result |
| --- | --- |
| `GET /api/v1/settings?offset&limit` | `200` page `{items, total, offset, limit}` ordered by key (`limit` 1–100, default 50) |
| `GET /api/v1/settings/{key}` | `200` setting, `404 NOT_FOUND` |
| `PUT /api/v1/settings/{key}` | `201` created / `200` replaced, `409 CONFLICT` on a concurrent create, `422 VALIDATION_ERROR` |
| `DELETE /api/v1/settings/{key}` | `204`, `404 NOT_FOUND` |
| All of the above | `503 SERVICE_UNAVAILABLE` (not configured) or `503 DATABASE_UNAVAILABLE` (unreachable) |

#### New configuration

`DATABASE_POOL_TIMEOUT_SECONDS` (10), `DATABASE_POOL_RECYCLE_SECONDS` (1800), now also passed through Compose with
`DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, `DATABASE_CONNECT_TIMEOUT_SECONDS`. Tests only: `TEST_DATABASE_URL`,
and optionally `TEST_POSTGRES_USER` / `TEST_POSTGRES_PASSWORD` / `TEST_POSTGRES_PORT` for `docker-compose.test.yml`.
The existing `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` setup is unchanged.

#### Dependencies

`SQLAlchemy[asyncio]==2.1.9` (adds greenlet 3.5.6, required for async), dev: `pytest-asyncio==1.5.0`.

#### Files created

```
docker-compose.test.yml
backend/app/database/naming.py  transaction.py  health.py
backend/app/models/__init__.py  base_model.py  application_setting.py
backend/app/repositories/__init__.py  base_repository.py  application_setting_repository.py
backend/app/schemas/application_setting.py
backend/app/services/application_settings_service.py
backend/app/api/routes/settings.py
backend/migrations/versions/2026_11_25_0001_create_application_settings.py
backend/tests/database/__init__.py  conftest.py  test_conventions.py  test_models.py  test_repository.py
backend/tests/database/test_sessions_and_transactions.py  test_application_settings_service.py  test_migrations.py
backend/tests/test_settings_api.py
```

#### Files modified

```
.env.example  docker-compose.yml  README.md  ARCHITECTURE.md  PROJECT_STATUS.md
backend/requirements.txt  requirements-dev.txt  pytest.ini
backend/app/main.py  api/deps.py  api/router.py
backend/app/core/config.py  core/exceptions.py  core/logging.py (public is_sensitive_key)
backend/app/database/__init__.py  base.py  session.py
backend/app/services/health_service.py
backend/migrations/env.py  script.py.mako
backend/tests/conftest.py  test_config.py  test_database_health.py
```

Removed: `backend/tests/test_migrations.py` (replaced by `tests/database/test_migrations.py`),
`backend/migrations/versions/.gitkeep`.

#### Commands executed and results (Module 02)

| Command | Result |
| --- | --- |
| `pip install -r requirements-dev.txt` (Python 3.12 venv) | OK |
| `alembic revision --autogenerate` against the test database | Detected `application_settings`; file tidied into revision `0001` |
| `alembic upgrade head`, `\d application_settings`, `alembic check`, `alembic downgrade base` | Table and all named constraints present; `No new upgrade operations detected`; downgrade OK |
| `pytest` without `TEST_DATABASE_URL` | **73 passed, 63 skipped** (skipped = the PostgreSQL tests) |
| `docker compose -f docker-compose.test.yml up -d --wait`, then `pytest` with `TEST_DATABASE_URL` | **136 passed, 0 skipped** |
| `pytest` with `TEST_DATABASE_URL` naming a non-test database, or equal to `DATABASE_URL` | Run refused before any test, as intended |
| Backend image built from the committed Dockerfile (plus the sandbox-only CA line, see Known issues), `docker compose up db backend` with a `.env` holding only `POSTGRES_PASSWORD` | db and backend **healthy**; container log shows `Running upgrade -> 0001` |
| `curl` `/`, `/health`, `/health/database` | 200 / 200 / 200 `ok` |
| `curl` PUT (new) / PUT (existing) / GET list / PUT `smtp.password` / DELETE / GET deleted | 201 / 200 (same id, newer `updated_at`) / 200 / 422 / 204 / 404 |
| `psql \dt`, `select * from alembic_version` in the db container | `application_settings`, `alembic_version` = `0001` |
| `docker compose stop db`, then `/api/v1/settings`, `/health/database`, `/health` | 503 `DATABASE_UNAVAILABLE` (no URL/host/user in body; log has only `OperationalError`), 503 `unavailable`, 200; 200 again after `start db` |
| `docker compose restart backend` | Migrations re-run as a no-op, app starts |
| `uvicorn app.main:app --loop asyncio:SelectorEventLoop` (Windows workaround, checked on Linux) | Starts and serves database requests |

Test coverage by area (136 PostgreSQL-enabled tests):

| Area | File | Tests |
| --- | --- | --- |
| Conventions (no DB) | `tests/database/test_conventions.py` | 7 |
| Base model: UUID, timestamps, timezone, soft delete | `tests/database/test_models.py` | 8 |
| Repository: CRUD, missing, pagination, count/exists, constraints, rollback | `tests/database/test_repository.py` | 21 |
| Sessions and transactions: lifecycle, cleanup, rollback, nesting, independent sessions, pool return | `tests/database/test_sessions_and_transactions.py` | 10 |
| Settings service and schemas: CRUD, duplicates (409), invalid input, secrets rejected/redacted | `tests/database/test_application_settings_service.py` | 22 |
| Migrations: config, naming, empty → head → base → head, structure, models match migrations | `tests/database/test_migrations.py` | 5 |
| Settings API: list, create, update, delete, missing, invalid payloads, pagination, secrets, per-request sessions, database not configured / unavailable | `tests/test_settings_api.py` | 24 |
| Health (incl. new health check) and Module 01 tests | `tests/test_database_health.py`, `test_config.py`, `test_errors.py`, `test_logging.py`, `test_system.py` | 39 |

Not run in Module 02: the frontend test suite and frontend build (no frontend file changed), and a native Windows
run (only Linux was available; the Windows event-loop handling in `tests/conftest.py` and the documented
`--loop asyncio:SelectorEventLoop` option are untested on Windows).

### Limitations recorded at the end of Module 02 (status now)

- `DELETE` has no "protected setting" rule yet: any existing setting can be deleted. Rules (and who may change
  settings) arrive with authentication and permissions.
- ~~No authentication on the settings API yet.~~ Resolved in Module 03: the settings API requires `settings:read` /
  `settings:manage`.
- `updated_at` is maintained by SQLAlchemy, not a database trigger: raw SQL updates must set it.
- If migrations have not been applied, settings endpoints return a generic 500 (logged with SQLSTATE `42P01`); the
  container always applies them on start.
- Running the backend natively on Windows without `--reload` needs `--loop asyncio:SelectorEventLoop` (psycopg async
  limitation). Docker is unaffected.

## Module 01 record

### Completed features

Backend
- FastAPI app "OpsPilot AI", v1.0.0, with description, OpenAPI docs (`/docs`, `/redoc`, `/openapi.json`).
- Endpoints: `GET /`, `GET /health`, `GET /health/database` (no URLs, hosts or credentials in responses).
- Pydantic Settings for all required variables; NVIDIA settings optional; validation of environment, log
  level, port, CORS origins (no `*`), PostgreSQL-only URL, secret length, https AI endpoint; production requires
  `SECRET_KEY`, `DATABASE_URL` and `APP_DEBUG=false`. Validation errors never echo input values.
- SQLAlchemy 2.x engine (pre-ping, bounded pool, connect timeout), session factory, declarative `Base` with
  naming conventions, request-scoped session dependency (commit / rollback / close), engine disposal on
  shutdown.
- Alembic wired to settings (no URL in `alembic.ini`); the container runs `alembic upgrade head` on start.
- Error envelope `{"success": false, "error": {code, message, details?, request_id}}` for 404, 405, 422,
  application errors and unhandled exceptions (generic 500, traceback in logs only).
- JSON logs with timestamp, level, module, message, request ID; secret-looking fields redacted; query strings
  not logged. `X-Request-ID` on every response (safe incoming IDs are reused).
- CORS restricted to configured origins.

Frontend
- React 19 + TypeScript (strict) + Vite + Tailwind 4 + React Router + TanStack Query + Lucide icons.
- App shell, home page (product name, description, application / backend / database status, auto refresh),
  reusable 404 page, error boundary.
- Central API client: base URL and timeout from env, JSON handling, typed responses, `ApiError` for HTTP,
  network, timeout and malformed-JSON failures, headers provider reserved for authentication.

Infrastructure
- Backend Dockerfile (python:3.12-slim, non-root, health check), frontend Dockerfile (Node build → nginx,
  port 8080, SPA fallback, health check).
- `docker-compose.yml`: db, backend, frontend; persistent `postgres_data` volume; health checks;
  `depends_on: service_healthy`; `restart: unless-stopped`; database on an internal-only network and not
  published; required `POSTGRES_PASSWORD`.
- `docker-compose.dev.yml`: publishes PostgreSQL on 127.0.0.1 only, for local development.
- Root `.env.example` documenting every setting; `.env` git-ignored.

Documentation
- `README.md`, `ARCHITECTURE.md`, this file.

### Commands executed and results (Module 01)

| Command | Result |
| --- | --- |
| `python3.12 -m venv .venv && pip install -r requirements-dev.txt` | OK |
| `pytest` (no `TEST_DATABASE_URL`) | **37 passed, 4 skipped** (the 4 need PostgreSQL) |
| `TEST_DATABASE_URL=postgresql://…@127.0.0.1:55432/opspilot_test pytest` (postgres:16-alpine container) | **41 passed, 0 skipped** |
| `npm install --save-exact lucide-react@1.70.0`, `npm uninstall @testing-library/user-event` | OK, 0 vulnerabilities |
| `npx tsc -b` | OK, no errors |
| `npm test` (`vitest run`) | **24 passed** in 6 files |
| `npm run build` | OK (JS 367 kB, 115 kB gzip) |
| `docker compose config -q` without `.env` | Fails as intended: `required variable POSTGRES_PASSWORD is missing a value` |
| `docker compose config -q` with `.env` (base and with dev override) | OK |
| `docker compose build` | Backend `pip install` failed in this sandbox: TLS-intercepting proxy CA not trusted inside build containers (environment-specific, see Known issues) |
| Images built from the same Dockerfiles plus a local-only CA line, then `docker compose up -d --no-build` | db, backend, frontend all **healthy** |
| `curl localhost:8000/` / `/health` / `/health/database` / `/nope` | 200 / 200 / 200 `ok` (17 ms) / 404 envelope |
| CORS preflight-style check with `Origin: http://localhost:5173` | `access-control-allow-origin: http://localhost:5173` |
| `curl localhost:5173/` and `/some/deep/route` | 200 / 200 (SPA fallback) |
| `psql \dt` in the db container | `alembic_version` exists (migrations ran) |
| `docker compose stop db`, then `/health/database` | **503 `unavailable`**, `/health` still 200; back to 200 after `start db` |
| Insert row, `docker compose down`, `up db`, select row | Row survived (volume persists) |
| `docker compose ps` | db port not published (`5432/tcp` only); with dev override `127.0.0.1:5432` |
| Backend container `id`, `env | grep -c PASSWORD` | uid 10001 (non-root); 0 password variables in backend |
| Headless Chromium on `http://localhost:5173` | Backend API and Database cards show **Connected**; 404 page renders; no console errors; checked at 1280 px and 390 px |
| Local route: `alembic upgrade head`, `uvicorn app.main:app`, `npx vite` with root `.env` | Backend reads root `.env`; Vite dev server serves the app; browser shows both cards Connected |

## Known issues

- **Docker build behind a TLS-intercepting proxy:** in the verification sandbox, `pip install` / `npm ci` inside
  `docker compose build` could not verify certificates because the sandbox's egress proxy CA is not in the
  base images. The images were therefore built from copies of the committed Dockerfiles with one extra line
  trusting that CA (`PIP_CERT` / `NODE_EXTRA_CA_CERTS`); that line is not committed. On a normal network
  `docker compose up --build` needs no change. Behind a corporate proxy, add its CA to the build.
- PostgreSQL keeps the password from its first start; changing `POSTGRES_PASSWORD` later requires changing it
  in the database or recreating the volume.
- `VITE_API_BASE_URL` is fixed at build time; changing it requires rebuilding the frontend image.

## Next module

Module 18, as defined by the project owner. Not started: waiting for review and approval of Module 17.
