# Troubleshooting a production installation

Start with:

```bash
./deploy/opspilot status          # containers, schema revision, database
./deploy/opspilot verify          # the full checklist; failed checks are marked [fail]
./deploy/opspilot logs backend    # or db, proxy, frontend
```

Logs never contain passwords, tokens or keys, so they are safe to share with support (check for business data in
SQL error messages first).

## Installation

| Symptom | Cause and fix |
| --- | --- |
| `check`: Docker daemon not reachable | `sudo systemctl enable --now docker`; add your user to the `docker` group and log in again. |
| `check`: port 80/443 in use | Another web server (nginx, Apache) is running: stop it, or set `HTTP_PORT`/`HTTPS_PORT` / `PROXY_BIND_ADDRESS`. |
| `.env already exists` | The installer never overwrites secrets. Continue with `install` (it reuses `.env`), or remove `.env` only on a server without data. |
| Build fails with certificate errors (`pip`, `npm`) | TLS-intercepting proxy: set `BUILD_CA_FILE` to its CA (PEM) in `.env`. Never disable verification. |
| Build cannot reach Docker Hub / PyPI / npm | Allow outbound HTTPS to `registry-1.docker.io`, `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org` during builds, or set Docker's `HTTPS_PROXY`. |
| `required variable ... is missing a value` | `OPSPILOT_DOMAIN`, `OPSPILOT_TLS` or `POSTGRES_PASSWORD` is empty in `.env`. |
| `Certificate file missing: deploy/certs/...` | `OPSPILOT_TLS` points at files that are not in `deploy/certs/`. |

## Startup

| Symptom | Cause and fix |
| --- | --- |
| Backend restarts, log `Configuration is invalid:` | The listed settings are invalid for production (see [ENVIRONMENT.md](ENVIRONMENT.md#required-and-secret-values)). Fix `.env`, `./deploy/opspilot restart backend`. `./deploy/opspilot cli check-config` is not available while it restarts; use `docker compose -f docker-compose.prod.yml run --rm --no-deps backend python -m app.cli check-config`. |
| Backend restarts, `Migrations are pending` | A new release was built but not migrated: `./deploy/opspilot migrate`. |
| Backend restarts, `migrated by a newer OpsPilot release` | Older code against a newer schema (checked-out tag too old, or a rollback): check out the newer release and `upgrade`, or restore the pre-upgrade backup ([UPGRADE.md](UPGRADE.md#rolling-back-after-a-successful-upgrade)). |
| Backend restarts, `Application database not ready` | PostgreSQL is down or still recovering: `./deploy/opspilot logs db`. Raise `DATABASE_WAIT_SECONDS` on slow disks. |
| `password authentication failed` in backend logs | `POSTGRES_PASSWORD` in `.env` differs from the one PostgreSQL was initialised with (it keeps the first). Put the original back, or change it inside PostgreSQL ([SECURITY.md](SECURITY.md#rotating-keys-and-passwords)). Never `down -v` to "fix" it: that deletes the data. |
| `proxy` unhealthy / not started | Backend or frontend not healthy yet (`status`); or an invalid `Caddyfile` value: `./deploy/opspilot logs proxy`. |
| Nothing comes back after a reboot | Docker not enabled at boot: `sudo systemctl enable docker`. Containers stopped with `stop` stay stopped: `./deploy/opspilot start`. |

## HTTPS and browser

| Symptom | Cause and fix |
| --- | --- |
| Let's Encrypt certificate not issued | DNS must point at this server, ports 80 and 443 reachable from the internet, `OPSPILOT_TLS` a valid e-mail. See `logs proxy`. On internal networks use `internal` or your own certificate. |
| Browser warns about the certificate with `internal` | Install the proxy's root CA on clients ([INSTALLATION.md](INSTALLATION.md#6-verify)). |
| Page loads but sign-in fails with a CSRF or CORS error | `CORS_ORIGINS` / `FRONTEND_BASE_URL` must be exactly the address in the browser bar, including a non-443 port. Restart the backend. |
| Users are signed out on reload | Cookies require HTTPS: always open the `https://` address. A reverse proxy in front of Caddy must forward HTTPS untouched or be listed in `trusted_proxies`. |
| `413 Request Entity Too Large` on schema import | Raise `PROXY_MAX_BODY_SIZE` (and `SCHEMA_IMPORT_MAX_BYTES` if needed), `./deploy/opspilot restart proxy backend`. |
| Requests time out in the browser | Raise `VITE_API_TIMEOUT_MS` (needs `upgrade` to rebuild) and the matching backend limits. |
| All users hit sign-in rate limits together | A proxy in front of Caddy hides client addresses: configure `trusted_proxies` in `deploy/Caddyfile`. |

## Features

| Symptom | Cause and fix |
| --- | --- |
| AI provider "Not configured" | Set the key and model in `.env` (restart backend) or Administration > Settings > AI provider. `cli check-config` shows which provider is configured. Outbound HTTPS to the provider must be allowed by the server firewall. |
| Stored AI key shown as not readable | The encryption key changed without rotation. Put the old key in `CONNECTOR_ENCRYPTION_PREVIOUS_KEYS`, restart, `cli rotate-connector-keys`; or enter the key again. |
| Connector test: destination not allowed | Add the host to `CONNECTOR_ALLOWED_HOSTS`; private addresses also need `CONNECTOR_ALLOWED_PRIVATE_NETWORKS`. |
| Connector test: certificate error | Internal CA: copy it to `deploy/trust/` and set `CONNECTOR_CA_BUNDLE=/etc/opspilot/trust/<file>.pem`. |
| Export fails or is interrupted | Large exports run inside the backend: raise `BACKEND_MEMORY_LIMIT` / `BACKEND_TMP_SIZE`; interrupted exports (restart during generation) must be requested again. |

## Migrations

| Symptom | Cause and fix |
| --- | --- |
| `Migration failed. All of its changes were rolled back` | Read the error above the message in the output. Typical causes: objects created by hand in the OpsPilot database, or a full disk. The schema is unchanged; fix the cause and run `./deploy/opspilot migrate` again (after an upgrade, `upgrade` already restarted the previous images). |
| Migration waits forever | Another migration run holds the lock (a stuck `migrate` container): `docker ps` and stop it. |

## Backups

| Symptom | Cause and fix |
| --- | --- |
| `Checksum mismatch` | The file is damaged or was changed. Use another backup. |
| `Test restore failed` | The archive is unusable; check free disk space in the database volume and try another backup. |
| Disk filling up | `docker system df -v`; prune old backups (`backup --prune`), drop leftover `_before_restore_` databases, set retention periods in Administration > Settings > Retention, rotate logs (`LOG_MAX_*`). `docker image prune` removes unused images only (never volumes). Never run `docker volume prune` on this server. |
