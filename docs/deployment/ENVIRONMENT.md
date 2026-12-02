# Environment variable reference (production)

Every value lives in `.env` in the installation folder, created by `./deploy/opspilot install` (or `init-env`) from
[`.env.production.example`](../../.env.production.example). The same file feeds Docker Compose (deployment values
such as ports and limits) and the backend (application settings). The frontend receives **no** value from it except
`VITE_API_TIMEOUT_MS`; nothing secret is ever built into browser code.

How values are read

- Plain `KEY=value` lines. No quotes, no spaces around `=`, avoid `$` (Compose interpolates it).
- After a change: `./deploy/opspilot restart` (or `restart backend`). `VITE_API_TIMEOUT_MS` needs a rebuild:
  `./deploy/opspilot upgrade`.
- The backend validates everything at start (`python -m app.cli check-config`, also run by `./deploy/opspilot verify`)
  and refuses to start with an invalid value. Messages name the setting, never its value.
- Settings that an administrator can change in the browser (Administration > Settings, Module 17) can only make an
  environment value stricter, never looser: the environment value is the ceiling.

## Required and secret values

| Variable | Required | Secret | Set by the installer | Notes |
| --- | --- | --- | --- | --- |
| `OPSPILOT_DOMAIN` | yes | no | from `--domain` | Host name users open. |
| `OPSPILOT_TLS` | yes | no | from `--tls` | See below. |
| `CORS_ORIGINS` | yes | no | `https://<domain>` | Production refuses `http://` origins and `*`. |
| `FRONTEND_BASE_URL` | recommended | no | `https://<domain>` | Base of password-reset links. Must be `https://`. |
| `POSTGRES_PASSWORD` | yes | **yes** | 32 random characters | Production refuses passwords under 16 characters, defaults (`postgres`, `opspilot`, ...), the user name or placeholders. |
| `SECRET_KEY` | yes | **yes** | 64 random URL-safe characters | Signs access tokens. Production refuses missing or placeholder values. |
| `CONNECTOR_ENCRYPTION_KEY` | yes | **yes** | 32 random bytes, base64 | Encrypts connector credentials **and** AI provider keys stored in the database. Must differ from `SECRET_KEY`. Required in production. |
| `CONNECTOR_ENCRYPTION_PREVIOUS_KEYS` | no | **yes** | empty | Only during a key rotation ([SECURITY.md](SECURITY.md#rotating-keys-and-passwords)). |
| `NVIDIA_API_KEY` / `OPENAI_COMPATIBLE_API_KEY` | no | **yes** | empty | AI provider keys. Can instead be entered in Administration > Settings > AI provider (stored encrypted). |

Set by `docker-compose.prod.yml` for the backend and therefore **not** read from `.env`: `APP_ENV=production`,
`APP_DEBUG=false`, `DATABASE_URL` (built from `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` and the `db` host),
`EXPORT_STORAGE_DIR=/app/exports` (the `export_data` volume), `RUN_MIGRATIONS=false` (migrations run in the controlled
`migrate` step), and `FORWARDED_ALLOW_IPS=*` (the backend is reachable only from the proxy network, so the client
address forwarded by the proxy is trusted). `OPSPILOT_ADMIN_PASSWORD`, `OPSPILOT_NEW_PASSWORD` and
`TEST_DATABASE_URL` are forced empty in the backend containers even if present in `.env`.

Validation enforced only when `APP_ENV=production` (backend `app/core/config.py`): `APP_DEBUG=false`; `SECRET_KEY`,
`DATABASE_URL` and `CONNECTOR_ENCRYPTION_KEY` set; no placeholder `SECRET_KEY`; strong database password; `https://`
CORS origins, `FRONTEND_BASE_URL` and OpenAI-compatible URL; `AUTH_COOKIE_SECURE` not false; `CONNECTOR_ALLOW_HTTP`
false; no loopback range in `CONNECTOR_ALLOWED_PRIVATE_NETWORKS`.

Backend container only (entrypoint): `DATABASE_WAIT_SECONDS` (default 90) is how long the backend waits for PostgreSQL
before exiting so Docker restarts it.

## All variables

Grouped as in `.env.production.example`. "Example default" is the value shipped in the template; empty means unset.
Module documents in `docs/` explain each feature's limits in detail.

### Installation and reverse proxy (deployment)

| Variable | Example default | Notes |
| --- | --- | --- |
| `OPSPILOT_PROJECT_NAME` | `opspilot-prod` | Docker Compose project name of this installation: prefixes containers, volumes and images. Use a different name for each OpsPilot installation on the same host. (Deliberately not COMPOSE_PROJECT_NAME, which would also rename the development and test Compose projects started from this folder.) |
| `OPSPILOT_DOMAIN` | `opspilot.example.com` | Host name users open in the browser (DNS must point at this server). |
| `OPSPILOT_TLS` | `internal` | **Required.** An e-mail address (public Let's Encrypt certificate; ports 80 and 443 reachable from the internet), `internal` (the proxy's own CA, for internal networks), or `/certs/<cert>.pem /certs/<key>.pem` (your own files in `deploy/certs/`). |
| `PROXY_BIND_ADDRESS` | `0.0.0.0` | Host address and ports the proxy listens on (0.0.0.0 = every interface). |
| `HTTP_PORT` | `80` | Host port for HTTP (redirects to HTTPS; Let's Encrypt needs 80). |
| `HTTPS_PORT` | `443` | Host port for HTTPS. If not 443, the origin in `CORS_ORIGINS` must include it. |
| `PROXY_MAX_BODY_SIZE` | `10MB` | Largest request body the proxy accepts (schema imports are the largest requests). |
| `PROXY_HSTS` | `max-age=31536000` | Strict-Transport-Security header. Add "; includeSubDomains" only if every subdomain of OPSPILOT_DOMAIN is HTTPS. |
| `OPSPILOT_IMAGE_TAG` | `latest` | Tag given to the locally built images (the upgrade command keeps the previous build as "rollback"). |
| `BUILD_CA_FILE` | (empty) | Optional PEM file with extra CA certificates for building images behind a TLS-intercepting proxy. Never stored in the images. |

### Resource limits (deployment)

| Variable | Example default | Notes |
| --- | --- | --- |
| `BACKEND_CPUS` | `2` | CPU cores and memory per container. Raise BACKEND_MEMORY_LIMIT for large exports (they are generated inside the backend process). |
| `BACKEND_MEMORY_LIMIT` | `2g` |  |
| `BACKEND_TMP_SIZE` | `512m` | Size of the backend's in-memory /tmp (export rendering scratch space). |
| `DB_CPUS` | `2` |  |
| `DB_MEMORY_LIMIT` | `2g` |  |
| `FRONTEND_CPUS` | `0.5` |  |
| `FRONTEND_MEMORY_LIMIT` | `128m` |  |
| `PROXY_CPUS` | `1` |  |
| `PROXY_MEMORY_LIMIT` | `256m` |  |
| `LOG_MAX_SIZE` | `20m` | Container log rotation (per container: size of one file, number of files). |
| `LOG_MAX_FILES` | `5` |  |

### Backups (deployment)

| Variable | Example default | Notes |
| --- | --- | --- |
| `BACKUP_DIR` | `./backups` | Where ./deploy/opspilot backup writes (relative to the installation folder, or absolute). Keep copies off this server as well. |
| `BACKUP_RETENTION_DAYS` | `14` | Backups older than this many days are removed by "backup --prune" (0 keeps all). |

### Application

| Variable | Example default | Notes |
| --- | --- | --- |
| `APP_NAME` | `OpsPilot AI` |  |
| `LOG_LEVEL` | `INFO` |  |
| `DATABASE_WAIT_SECONDS` | `90` | Seconds the backend waits for PostgreSQL at start before exiting (Docker restarts it). |

### Application database

| Variable | Example default | Notes |
| --- | --- | --- |
| `POSTGRES_USER` | `opspilot` | OpsPilot's own PostgreSQL database (never your company's business database). Generated: 32 random URL-safe characters. Changing it later requires changing it inside PostgreSQL too (see TROUBLESHOOTING.md). openssl rand -base64 48 \| tr -dc 'A-Za-z0-9' \| head -c 32 |
| `POSTGRES_PASSWORD` | (empty) |  |
| `POSTGRES_DB` | `opspilot` |  |
| `POSTGRES_MAX_CONNECTIONS` | `100` | PostgreSQL server settings. |
| `POSTGRES_SHARED_BUFFERS` | `256MB` |  |
| `POSTGRES_SHM_SIZE` | `256m` |  |
| `POSTGRES_LOG_MIN_DURATION_MS` | `5000` | Statements slower than this are logged (milliseconds, statement text only, no parameters). |
| `DATABASE_POOL_SIZE` | `5` | Backend connection pool (one backend process). |
| `DATABASE_MAX_OVERFLOW` | `10` |  |
| `DATABASE_POOL_TIMEOUT_SECONDS` | `10` |  |
| `DATABASE_POOL_RECYCLE_SECONDS` | `1800` |  |
| `DATABASE_CONNECT_TIMEOUT_SECONDS` | `5` |  |

### Browser access

| Variable | Example default | Notes |
| --- | --- | --- |
| `CORS_ORIGINS` | `https://opspilot.example.com` | Must be exactly https://<OPSPILOT_DOMAIN> (the installer sets both). |
| `FRONTEND_BASE_URL` | `https://opspilot.example.com` | Address used in password-reset links. Same value as CORS_ORIGINS. |

### Security

| Variable | Example default | Notes |
| --- | --- | --- |
| `SECRET_KEY` | (empty) | Generated. Signs access tokens (at least 32 characters). Rotating it signs everyone out of their current access token only; sessions survive. openssl rand -base64 48 \| tr '+/' '-_' \| tr -d '=' |

### Authentication

| Variable | Example default | Notes |
| --- | --- | --- |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `15` |  |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` |  |
| `SESSION_ABSOLUTE_MAX_DAYS` | `30` |  |
| `REFRESH_REUSE_GRACE_SECONDS` | `20` | Seconds a just-rotated refresh token answers "conflict" (two tabs refreshing at once). |
| `AUTH_COOKIE_SECURE` | (empty) | Production always uses Secure cookies; leave empty. |
| `AUTH_COOKIE_SAMESITE` | `strict` |  |
| `AUTH_COOKIE_DOMAIN` | (empty) |  |
| `AUTH_RECORD_CLIENT_METADATA` | `true` |  |
| `PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` | `30` |  |
| `PASSWORD_RESET_ADMIN_LINKS_ENABLED` | `true` |  |
| `LOGIN_MAX_FAILED_ATTEMPTS` | `5` |  |
| `LOGIN_LOCKOUT_BASE_SECONDS` | `60` |  |
| `LOGIN_LOCKOUT_MAX_SECONDS` | `900` |  |
| `AUTH_RATE_LIMIT_WINDOW_SECONDS` | `300` | Sign-in rate limits per AUTH_RATE_LIMIT_WINDOW_SECONDS, per client address (the proxy forwards the real address) and per account. |
| `AUTH_RATE_LIMIT_PER_IP` | `30` |  |
| `AUTH_RATE_LIMIT_PER_ACCOUNT` | `10` |  |
| `AUTH_REFRESH_RATE_LIMIT_PER_IP` | `300` |  |

### Permission engine (Module 04)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AUTHORIZATION_POLICY_MAX_DEPTH` | `4` | Deepest AND/OR nesting allowed in a permission's row filters, and the most conditions one permission policy may contain. |
| `AUTHORIZATION_POLICY_MAX_CONDITIONS` | `50` |  |
| `AUTHORIZATION_CACHE_SIZE` | `1024` | Users whose resolved permissions are cached per backend process (0 disables). The cache is checked against a database revision on every decision, so it is never stale; it only saves the role/permission join queries. |

### Schema registry (Module 06)

| Variable | Example default | Notes |
| --- | --- | --- |
| `SCHEMA_IMPORT_MAX_BYTES` | `5242880` | Imported schema metadata is treated as untrusted input. Largest import request body (bytes), deepest JSON nesting, and the most tables, columns per table and relationships one schema source may hold. |
| `SCHEMA_IMPORT_MAX_DEPTH` | `10` |  |
| `SCHEMA_MAX_TABLES` | `2000` |  |
| `SCHEMA_MAX_COLUMNS_PER_TABLE` | `1000` |  |
| `SCHEMA_MAX_RELATIONSHIPS` | `5000` |  |

### Company API connector (Module 07)

| Variable | Example default | Notes |
| --- | --- | --- |
| `CONNECTOR_ENCRYPTION_KEY` | (empty) | OpsPilot never connects to your business database. It calls ONE company HTTPS GET endpoint that runs SQL for it (see docs/CONNECTORS.md). REQUIRED in production. Generated: a dedicated AES-256 key (32 random bytes, base64) that encrypts connector API keys, secret headers and the AI provider keys entered under Administration > Settings. It must differ from SECRET_KEY. openssl rand -base64 32 LOSING IT MAKES EVERY STORED CREDENTIAL UNREADABLE (they must then be re-entered). Keep a copy offline. Rotation: docs/deployment/SECURITY.md. |
| `CONNECTOR_ENCRYPTION_PREVIOUS_KEYS` | (empty) | Key rotation only: the OLD key(s), comma-separated, while ./deploy/opspilot cli rotate-connector-keys re-encrypts everything with the new key. Empty it afterwards and restart. |
| `CONNECTOR_ALLOWED_HOSTS` | (empty) | REQUIRED: hosts the connector may call. Nothing is allowed until you list it. Comma-separated exact host names, or *.example.com for any subdomain. CONNECTOR_ALLOWED_HOSTS=company-backend.example.com |
| `CONNECTOR_ALLOWED_PRIVATE_NETWORKS` | (empty) | Private address ranges (CIDR) the connector may reach. Private, loopback and link-local addresses are blocked by default to prevent SSRF. Approve only the network where your company API actually lives, e.g. 10.20.0.0/16. Link-local (169.254.x.x, cloud metadata) is never allowed. |
| `CONNECTOR_ALLOW_HTTP` | `false` | Plain http:// connector URLs are refused in production. Keep false. |
| `CONNECTOR_CA_BUNDLE` | (empty) | Optional path (inside the backend container) to extra CA certificates (PEM) if your company API uses an internal CA. TLS is always verified. See docs/deployment/PRODUCTION.md, "Internal certificate authorities". |
| `CONNECTOR_MAX_URL_LENGTH` | `8192` | Hard limits that per-connector settings can never exceed. Longest request URL (bytes). SQL travels in the URL, and longer queries are rejected rather than truncated. Match it to your API's server/proxy limit. |
| `CONNECTOR_MAX_RESPONSE_BYTES_LIMIT` | `52428800` |  |
| `CONNECTOR_MAX_TIMEOUT_SECONDS` | `120` |  |
| `CONNECTOR_POOL_MAX_CONNECTIONS` | `20` | Shared outbound HTTP connection pool (per backend process). |
| `CONNECTOR_POOL_MAX_KEEPALIVE` | `10` |  |

### AI provider (Module 08)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AI_PROVIDER` | `nvidia` | Optional. With no API key/model the application still starts; the AI provider page simply shows "Not configured". See docs/AI_PROVIDERS.md. The key stays on the server: never sent to the browser and never logged. Administrators can also enter keys under Administration > Settings > AI provider; those are stored encrypted with CONNECTOR_ENCRYPTION_KEY. After changing these values restart the backend:  ./deploy/opspilot restart backend Which provider the application uses: nvidia (default) or openai_compatible. |
| `NVIDIA_API_KEY` | (empty) | NVIDIA API. Create a key at https://build.nvidia.com (it starts with "nvapi-"). Paste it without quotes or spaces. |
| `NVIDIA_BASE_URL` | `https://integrate.api.nvidia.com/v1` |  |
| `NVIDIA_MODEL` | (empty) | The model id exactly as NVIDIA lists it, e.g. meta/llama-3.1-70b-instruct |
| `OPENAI_COMPATIBLE_API_KEY` | (empty) | Any other OpenAI-compatible endpoint (only used with AI_PROVIDER=openai_compatible). Base URL up to and including /v1. https:// required in production. |
| `OPENAI_COMPATIBLE_BASE_URL` | (empty) |  |
| `OPENAI_COMPATIBLE_MODEL` | (empty) |  |
| `AI_TEMPERATURE` | `0.2` | Generation defaults. Requests may lower AI_MAX_OUTPUT_TOKENS, never raise it. |
| `AI_MAX_OUTPUT_TOKENS` | `1024` |  |
| `AI_REQUEST_TIMEOUT_SECONDS` | `60` | Seconds one provider request may take. |
| `AI_MAX_RETRIES` | `2` | Extra attempts for transient failures only (connection refused, HTTP 429/502/503). Authentication errors and timeouts after sending are never retried. 0 disables retries. |
| `AI_RETRY_MAX_WAIT_SECONDS` | `20` | Longest wait between attempts (also caps the provider's Retry-After). |
| `AI_TEST_RATE_LIMIT_PER_USER` | `10` | "Run test" clicks allowed per administrator per 5 minutes (each spends a few tokens). |
| `AI_JSON_RESPONSE_FORMAT` | `false` | Ask the provider for JSON output ({"type": "json_object"}) on structured requests. Leave false unless your model supports it; the backend validates the JSON either way. |

### Question understanding (Module 09)

| Variable | Example default | Notes |
| --- | --- | --- |
| `BUSINESS_TIMEZONE` | `UTC` | IANA timezone used to resolve "yesterday", "last month" and similar. An administrator can override it from the browser (application setting business.timezone); this is the fallback. Default: UTC. |
| `AI_UNDERSTAND_RATE_LIMIT_PER_USER` | `20` | Interpretation requests (understand + preview) per user per minute. |
| `AI_UNDERSTAND_MAX_SCHEMA_TABLES` | `12` | Most permitted tables sent to the model for one question (larger schemas are narrowed by keyword relevance). |
| `AI_UNDERSTAND_MAX_CORRECTIONS` | `1` | Extra model requests allowed to correct invalid output (0 to 3). |
| `AI_UNDERSTAND_MAX_OUTPUT_TOKENS` | `1500` | Output token ceiling for one interpretation. |
| `AI_UNDERSTAND_INFER_MEANINGS` | `true` | Work out everyday business wording (profit, best sellers, clients) from the schema when no business term defines it, and show the user how it was calculated. `false` is strict mode: only defined business terms are used. Also adjustable under Settings, AI provider. |

### SQL generation (Module 10)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AI_SQL_RATE_LIMIT_PER_USER` | `10` | Generated SQL is untrusted: it is stored and shown, never executed by this module. Generation requests (generate + regenerate) per user per minute. |
| `AI_SQL_MAX_REGENERATIONS` | `2` | Extra model requests when generated SQL fails preliminary validation (0 to 3). |
| `AI_SQL_MAX_MANUAL_REGENERATIONS` | `3` | Manual "Regenerate SQL" requests allowed per interpreted question. |
| `AI_SQL_MAX_OUTPUT_TOKENS` | `1500` | Output token ceiling for one SQL generation request. |
| `AI_SQL_MAX_SCHEMA_TABLES` | `8` | Most tables sent as SQL context (the question's tables plus join paths). |
| `AI_SQL_MAX_ROW_LIMIT` | `1000` | Largest row limit a generated query may use; detail queries must always be limited. |
| `AI_SQL_INTENT_MAX_AGE_MINUTES` | `60` | Minutes an interpreted question may be used for SQL generation (relative dates age). |

### SQL security guard (Module 11)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AI_SQL_VALIDATION_RATE_LIMIT_PER_USER` | `30` | Every generated query is re-checked here before it may reach a connector. See docs/SQL_SECURITY.md. Validation requests per user per minute. |
| `AI_SQL_APPROVAL_TTL_SECONDS` | `300` | Seconds an execution approval stays usable (single use, bound to the exact SQL). |
| `AI_SQL_GUARD_MAX_SQL_LENGTH` | `20000` | Longest SQL text the guard will parse. |
| `AI_SQL_GUARD_MAX_JOINS` | `6` | Complexity limits (queries above any limit are rejected, never trimmed). |
| `AI_SQL_GUARD_MAX_TABLES` | `8` |  |
| `AI_SQL_GUARD_MAX_NESTING_DEPTH` | `3` |  |
| `AI_SQL_GUARD_MAX_CTES` | `5` |  |
| `AI_SQL_GUARD_MAX_SUBQUERIES` | `6` |  |
| `AI_SQL_GUARD_MAX_EXPRESSIONS` | `600` |  |
| `AI_SQL_GUARD_MAX_RESULT_ROWS` | `1000` | Most rows an approved query may return; a LIMIT is added when missing. |
| `AI_SQL_GUARD_MAX_EXECUTION_SECONDS` | `30` | Timeout the company API must apply (passed with the approval; the guard cannot enforce it remotely). |
| `AI_SQL_GUARD_ALLOW_WINDOW_FUNCTIONS` | `false` | Off by default; turn on only if your company API is sized for them. |
| `AI_SQL_GUARD_ALLOW_SET_OPERATIONS` | `false` |  |
| `AI_SQL_GUARD_ALLOW_CROSS_SCHEMA` | `false` | Allow one query to read from more than one database schema. |
| `AI_SQL_GUARD_ALLOWED_NAMESPACES` | (empty) | Comma-separated schema namespaces the guard accepts (empty = every registered namespace). |
| `AI_SQL_GUARD_EXTRA_FUNCTIONS` | (empty) | Extra allowed functions, comma-separated as dialect:function (e.g. postgres:date_part). |
| `AI_SQL_GUARD_APPROVED_JOINS` | (empty) | Extra approved joins beyond registered relationships, comma-separated as schema.table.column=schema.table.column. |

### Query execution and results (Module 12)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AI_SQL_EXEC_RATE_LIMIT_PER_USER` | `20` | See docs/QUERY_EXECUTION.md. Execution runs only guard-approved SQL through the connector. Execution requests each user may make per minute. |
| `AI_SQL_EXEC_MAX_CONCURRENT_PER_USER` | `2` | Executions one user may have in flight at once. |
| `AI_SQL_EXEC_MAX_DURATION_SECONDS` | `30` | Hard ceiling for one execution; longer connector timeouts are cut to it. |
| `AI_SQL_EXEC_MAX_RESPONSE_BYTES` | `5242880` | Largest company API response read (the connector's own limit applies when lower). |
| `AI_SQL_EXEC_MAX_ROWS` | `1000` | Rows kept per result; extra rows are dropped and the result is marked truncated. |
| `AI_SQL_EXEC_MAX_COLUMNS` | `100` | Columns per result; more rejects the result. |
| `AI_SQL_EXEC_MAX_CELL_LENGTH` | `10000` | Longest single string value; longer rejects the result (values are never cut). |
| `AI_SQL_EXEC_MAX_NESTING_DEPTH` | `5` | Deepest JSON nesting inside one value. |
| `AI_SQL_EXEC_MAX_RESULT_BYTES` | `2097152` | Largest normalised result kept; rows beyond it are dropped and marked truncated. |
| `AI_SQL_EXEC_RESULT_RETENTION_MINUTES` | `60` | How long result rows are kept for the requesting user (metadata and audit stay). |

### Answer generation (Module 13)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AI_ANSWER_RATE_LIMIT_PER_USER` | `10` | See docs/ANSWER_GENERATION.md. Answers explain delivered results; numbers are checked against the data. Answer generations and regenerations each user may request per minute. |
| `AI_ANSWER_MAX_CORRECTIONS` | `1` | Extra model request when an answer fails factual validation (0 or 1). |
| `AI_ANSWER_MAX_MANUAL_REGENERATIONS` | `3` | Manual regenerations allowed per execution. |
| `AI_ANSWER_MAX_OUTPUT_TOKENS` | `1500` | Output token ceiling for one answer. |
| `AI_ANSWER_MAX_CONTEXT_ROWS` | `50` | Most result rows sent to the model (facts always use every delivered row). |

### Visualizations (Module 15)

| Variable | Example default | Notes |
| --- | --- | --- |
| `AI_VIZ_MAX_CHART_POINTS` | `500` | See docs/VISUALIZATION.md. Charts are built only from delivered, re-authorized results. Most points one chart plots (larger results are shown as a paged table). |
| `AI_VIZ_MAX_CATEGORIES` | `50` | Most categories in a bar chart / in a pie or donut chart. |
| `AI_VIZ_MAX_PIE_CATEGORIES` | `8` |  |
| `AI_VIZ_MAX_SERIES` | `6` | Most series (measures) in one chart. |
| `AI_VIZ_TABLE_PAGE_SIZE` | `50` | Table rows rendered at once. |
| `AI_VIZ_MAX_LABEL_LENGTH` | `60` | Longest label kept in a chart configuration. |
| `AI_VIZ_MAX_CONFIG_BYTES` | `32768` | Largest chart configuration accepted, in bytes. |
| `AI_VIZ_MAX_SAVED_PER_EXECUTION` | `20` | Saved visualizations per execution and user. |
| `AI_VIZ_RATE_LIMIT_PER_USER` | `30` | Visualization generations and drill-downs each user may request per minute. |

### Data export and reports (Module 16)

| Variable | Example default | Notes |
| --- | --- | --- |
| `EXPORT_RETENTION_HOURS` | `24` | See docs/EXPORTS.md. Exports are built only from your own, re-authorized results, answers and charts. Generated files live in the export_data volume (EXPORT_STORAGE_DIR is set by docker-compose.prod.yml). Defaults for the administrator settings (changeable at run time under Exports > Settings): hours a file can be downloaded before it is deleted, |
| `EXPORT_MAX_ROWS` | `100000` | most rows in one export (larger results are refused, never cut), |
| `EXPORT_MAX_FILE_BYTES` | `52428800` | largest generated file in bytes, |
| `EXPORT_MAX_GENERATION_SECONDS` | `60` | longest generation in seconds, |
| `EXPORT_PDF_MAX_TABLE_ROWS` | `500` | rows printed in a PDF table (the PDF says when rows are left out), |
| `EXPORT_BACKGROUND_THRESHOLD_ROWS` | `2000` | and the row count above which exports are generated in the background (0: always). |
| `EXPORT_MAX_ACTIVE_PER_USER` | `3` | Exports one user may have in progress, and export requests per user per minute. |
| `EXPORT_RATE_LIMIT_PER_USER` | `20` |  |
| `EXPORT_CLEANUP_INTERVAL_SECONDS` | `300` | Seconds between cleanups of expired, interrupted and orphaned export files (0: off). |
| `AUDIT_RETENTION_INTERVAL_SECONDS` | `21600` | Module 17: seconds between automatic removals of audit and AI usage records older than the retention periods set in Administration > Settings > Retention (empty periods keep everything). 0 disables the automatic run. |
| `BUSINESS_CURRENCY` | (empty) | Company display conventions when the settings business.currency / business.locale are not set. Currency: ISO 4217 code; empty = not configured (amounts shown without a currency). Never assumed. |
| `BUSINESS_LOCALE` | `en-US` | Locale: BCP 47 tag such as en-US, en-IN, de-DE. |

### Frontend

| Variable | Example default | Notes |
| --- | --- | --- |
| `VITE_API_TIMEOUT_MS` | `30000` | The production build calls the API on its own origin (VITE_API_BASE_URL=/ is fixed in docker-compose.prod.yml). Browser request timeout in milliseconds; keep it above the longest export or query you expect. Rebuild after changing. |
