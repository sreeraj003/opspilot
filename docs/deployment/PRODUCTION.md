# Production deployment guide

How the production stack is built, how it starts, what it exposes, and how to verify it. Installation steps are in
[INSTALLATION.md](INSTALLATION.md); settings in [ENVIRONMENT.md](ENVIRONMENT.md); security and key handling in
[SECURITY.md](SECURITY.md).

## Architecture

```
users ──HTTPS 443 / HTTP 80──▶ proxy (Caddy 2.10)
                                 │  /api/*, /health, /health/*     ─ edge_api (internal) ─▶ backend :8000 (FastAPI, uvicorn)
                                 │  everything else                ─ edge_web (internal) ─▶ frontend :8080 (nginx, static SPA)
                                 │
backend ── data (internal) ──▶ db :5432 (PostgreSQL 16)
backend ── egress ──▶ AI provider, company API connector (only the hosts administrators allow)
migrate (one-shot, same image as backend) ── data ──▶ db
```

| Service | Image | Runs as | Published | Persistent data |
| --- | --- | --- | --- | --- |
| `proxy` | `caddy:2.10-alpine` | root in the container, every capability dropped except `NET_BIND_SERVICE` | 80, 443 (tcp+udp) | `caddy_data` (certificates, local CA), `caddy_config` |
| `frontend` | built from `frontend/Dockerfile` on `nginxinc/nginx-unprivileged:1.28-alpine` | uid 101 | no | none |
| `backend` | built from `backend/Dockerfile` on `python:3.12-slim` | uid 10001 | no | `export_data` at `/app/exports` |
| `migrate` | backend image, command `migrate` (profile `tools`) | uid 10001 | no | none |
| `db` | `postgres:16-alpine` | postgres (entrypoint drops root) | no | `postgres_data` |

The browser loads the web app and calls the API on **the same origin** (`VITE_API_BASE_URL=/` at build time), so the
refresh-token cookie stays `Secure; HttpOnly; SameSite=Strict`, and CORS is limited to that one origin. The API
documentation (`/docs`, `/redoc`, `/openapi.json`) is not routed by the proxy.

All containers: `restart: unless-stopped` (except `migrate`), `no-new-privileges`, JSON log files rotated by Docker
(`LOG_MAX_SIZE` x `LOG_MAX_FILES`). Backend, frontend and proxy have a read-only root filesystem with a small `tmpfs`
for `/tmp`.

## Startup and dependency handling

1. `db` becomes healthy when `pg_isready` succeeds.
2. `migrate` (only when run explicitly by install, migrate, upgrade or restore) validates the configuration, waits for
   the database and runs `alembic upgrade head`.
3. `backend` (entrypoint `serve`): `check-config` (exit on invalid configuration), `wait-for-database` (up to
   `DATABASE_WAIT_SECONDS`), `migration-status` (refuses to start when migrations are pending or the database was
   migrated by a newer release), then uvicorn with one worker, proxy headers trusted, no `Server` header and a 30 s
   graceful shutdown. Health check: `GET /health`.
4. `frontend` health check: `GET /healthz`.
5. `proxy` starts after backend and frontend are healthy; its own health check is a loopback-only endpoint.

`depends_on` is applied by `docker compose up`. After a reboot the Docker daemon restarts the containers on its own;
ordering then comes from the backend's own wait loop and from exiting (and being restarted by Docker) when the database
is not ready. This was tested by stopping and starting the Docker daemon with the stack running.

## Database migrations

- Migrations never run as a side effect of a production start (`RUN_MIGRATIONS=false`). They run in the controlled
  `migrate` step: `./deploy/opspilot migrate`, or as part of `install`, `upgrade` and `restore`.
  `./deploy/opspilot migrate` and `upgrade` take a verified backup first.
- All pending migrations run in **one transaction**. PostgreSQL DDL is transactional, so a failure rolls everything back
  and leaves the schema at the previous revision. The backend then stays stopped (it refuses a pending schema).
- A PostgreSQL advisory lock serializes migration runs, so two runners can never interleave.
- `python -m app.cli migration-status` exits `0` (current), `3` (pending) or `4` (database newer than this release).
- Upgrades never delete data: no command used by install, upgrade, migrate or restore removes volumes, and restore
  renames the previous database instead of dropping it.

Development Compose (`docker-compose.yml`) keeps the earlier behaviour: `RUN_MIGRATIONS` defaults to `true`, so the
backend applies migrations when it starts.

## Network exposure

- Only the proxy publishes ports (`PROXY_BIND_ADDRESS`, `HTTP_PORT`, `HTTPS_PORT`). PostgreSQL and the backend are
  not reachable from the host network.
- `data`, `edge_api` and `edge_web` are Docker `internal` networks (no route outside Docker). The backend alone joins
  `egress` for its outbound calls. The connector's SSRF protection (allowed hosts, private-network approval, no
  link-local, HTTPS only in production) is unchanged.
- The backend trusts `X-Forwarded-For` from any peer (`FORWARDED_ALLOW_IPS=*`) because only the proxy can reach it.
  Caddy replaces any client-supplied `X-Forwarded-For` with the real client address, so rate limits and audit records
  see real addresses. If you put another load balancer in front of Caddy, add a `trusted_proxies` global option to
  `deploy/Caddyfile` for it.
- Restrict the server firewall to 80/443 from users plus SSH from administrators, for example
  `sudo ufw allow 443/tcp && sudo ufw allow 80/tcp && sudo ufw allow OpenSSH && sudo ufw enable`. Docker-published
  ports bypass some host firewalls (ufw); use `PROXY_BIND_ADDRESS` to bind to one interface when needed.

## HTTPS and headers

`deploy/Caddyfile` terminates TLS (`OPSPILOT_TLS`: Let's Encrypt, internal CA or your files), redirects HTTP to HTTPS,
enables HTTP/2 and HTTP/3, and sets on every response: `Strict-Transport-Security` (`PROXY_HSTS`),
`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`,
`Permissions-Policy`, `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy`, and removes `Server` and
`Via`. The web app gets a strict `Content-Security-Policy` (`script-src 'self'`, `connect-src 'self'`,
`frame-ancestors 'none'`; inline styles are allowed for the chart library). API responses get
`Content-Security-Policy: default-src 'none'` and `Cache-Control: no-store` unless the API sets its own.

## Limits and timeouts

| Layer | Limit | Setting |
| --- | --- | --- |
| Proxy | Request body | `PROXY_MAX_BODY_SIZE` (10MB) |
| Proxy | Header read 15 s, body read 60 s, response 330 s, idle 2 min | `deploy/Caddyfile` |
| Backend | Sign-in, refresh and per-feature rate limits, concurrency, result and export sizes | Module settings in [ENVIRONMENT.md](ENVIRONMENT.md) |
| Containers | CPU and memory | `BACKEND_CPUS`, `BACKEND_MEMORY_LIMIT`, `DB_*`, `FRONTEND_*`, `PROXY_*` |
| Backend | Scratch space | `BACKEND_TMP_SIZE` |
| PostgreSQL | Connections, shared buffers, shm | `POSTGRES_MAX_CONNECTIONS`, `POSTGRES_SHARED_BUFFERS`, `POSTGRES_SHM_SIZE` |
| Browser | Request timeout | `VITE_API_TIMEOUT_MS` (build time) |

## Logging

- Backend: one JSON object per line with request IDs; keys that look like secrets are redacted; query strings,
  tokens, cookies and SQL parameters are not logged; uvicorn's access log is replaced by the application's own.
- Proxy: no access log (the backend logs API requests); errors only.
- PostgreSQL: statements slower than `POSTGRES_LOG_MIN_DURATION_MS` (text only), `log_statement=none`.
- Read with `./deploy/opspilot logs [service]`. Docker rotates the files. Ship them to your log system with any Docker
  logging driver if needed.

The verification run confirmed that neither the database password nor stored API keys appear in any container log.

## Deployment verification process

Run after every installation, upgrade, restore or configuration change:

```bash
./deploy/opspilot verify [--login admin@company.com]
```

It checks: all four services running and healthy; configuration valid (and a summary of AI provider, connector hosts,
encryption key and secure cookies, without values); schema matches the release; administrator exists; PostgreSQL and
backend not published; backend and frontend non-root; export storage writable; `/health` and `/health/database`
through HTTPS with certificate verification; no connection details in health responses; web app served; security
headers present; anonymous request to a protected API refused (401); API schema not published; HTTP redirects to
HTTPS; and, with `--login`, a real sign-in and protected request.

Full release verification (what was done for Module 18, repeatable on a staging server):

| Area | Procedure |
| --- | --- |
| Build | `docker compose -f docker-compose.prod.yml build` |
| Fresh installation | Empty server: `./deploy/opspilot install ...`, then `create-admin`, then `verify --login` |
| Persistence after restart | `sudo systemctl restart docker` (or reboot), wait, `verify --login`: same administrator, same data |
| Existing installation migration | Restore a backup from the previous release onto staging, `./deploy/opspilot upgrade`, `verify` |
| Failed migration | Migration errors leave the schema at the old revision and the backend stopped; `rollback` restarts the old images |
| Backup and restore | `backup --verify`, change data, `restore <file> --yes`, confirm the data is back |
| AI and connectors | Set the provider key/model and `CONNECTOR_ALLOWED_HOSTS`, `restart backend`, `cli check-config`; in the app, Administration > AI provider "Run test" and Connectors "Test" |
| Exports | Run a question to a result and export it as CSV, Excel, PDF and PNG; download from Export history |

## Known limitations

- **One backend process.** Rate limits, single-use execution approvals and the background export and retention
  runners live in the API process, so the backend runs one uvicorn worker and does not scale horizontally. Scale
  vertically (`BACKEND_CPUS`, `BACKEND_MEMORY_LIMIT`).
- **Large exports run inside the API process** (Module 16). A big PDF or Excel file uses the backend's CPU and memory;
  a restart interrupts running exports (they are marked interrupted). Size `BACKEND_MEMORY_LIMIT` accordingly.
- Changing `VITE_API_TIMEOUT_MS` requires rebuilding the frontend image.
- PostgreSQL keeps the password from its first start (see [SECURITY.md](SECURITY.md#rotating-keys-and-passwords)).
- Images are built on the server from source; there is no image registry.
