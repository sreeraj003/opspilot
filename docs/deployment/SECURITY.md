# Production security, secrets and key rotation

## What the deployment enforces

| Area | Measure |
| --- | --- |
| Transport | HTTPS only through the proxy; HTTP redirects; HSTS; production refuses `http://` CORS origins, `http://` `FRONTEND_BASE_URL`, insecure cookies and plain-HTTP connectors. |
| Headers and CORS | CSP, `X-Frame-Options: DENY`, `nosniff`, referrer and permissions policies (see [PRODUCTION.md](PRODUCTION.md#https-and-headers)); CORS allows only the installation's own `https://` origin (never `*`), with credentials. |
| Exposure | Only the proxy publishes ports. PostgreSQL and the backend sit on internal Docker networks; the API schema is not routed. |
| Containers | Backend uid 10001, frontend uid 101; read-only root filesystems; all Linux capabilities dropped (the proxy keeps only `NET_BIND_SERVICE`); `no-new-privileges`; CPU and memory limits. |
| Secrets | Generated at installation from `/dev/urandom`; kept only in `.env` (mode 600); never in images (`.dockerignore` excludes `.env*`; build CA passed as a BuildKit secret), never in frontend variables, never logged. |
| Startup validation | The backend refuses to start in production without `SECRET_KEY`, `DATABASE_URL` or `CONNECTOR_ENCRYPTION_KEY`, with a placeholder `SECRET_KEY`, or with a weak or default database password. Error messages name the setting, never the value. |
| Health endpoints | `/health` returns only status, service name, version, environment and time; `/health/database` only status and latency. No URL, host, user or driver message. Detailed system health stays behind `usage.read` (Module 17). |
| Logging | JSON logs with secret-looking keys redacted; no query strings, tokens, cookies or SQL parameters; no proxy access log. |
| Rate limits | The existing per-IP / per-account / per-user limits of Modules 03 to 17 now see real client addresses (forwarded by the proxy). The proxy caps request bodies. |
| Unchanged | Authentication, dynamic permissions, SQL guard, connector SSRF protection and export authorization are not modified by Module 18. |

## File and volume protection

- `.env`: owner-only (`600`). The management script re-tightens it if it finds looser permissions. Back it up
  encrypted and separately from database backups.
- `backups/`: created `700`, files `600`. Database dumps contain all business metadata, audit records and the
  encrypted credentials; treat them like the database.
- `deploy/certs/` private keys: `600`, never committed (`.gitignore`).
- Docker volumes live under `/var/lib/docker/volumes` (root only). Encrypt the server disk (LUKS or your cloud
  provider's disk encryption) for protection at rest.
- Members of the `docker` group can read every volume and secret: limit it to server administrators.

## What to keep safe

| Secret | If lost | If leaked |
| --- | --- | --- |
| `CONNECTOR_ENCRYPTION_KEY` | Every stored connector credential, secret header and administrator-entered AI key becomes unreadable. The rest of the data is fine; re-enter those credentials. | Anyone with a database copy can decrypt those credentials: rotate the key **and** the credentials at their source. |
| `SECRET_KEY` | Generate a new one: users only need to sign in again for a new access token (sessions survive). | Attackers could forge access tokens: rotate immediately. |
| `POSTGRES_PASSWORD` | Reset it inside PostgreSQL (below). | Only reachable from inside Docker, but rotate it. |
| Administrator password | `./deploy/opspilot cli reset-password --email <admin>` on the server. | Reset it; sessions of that account are revoked. |

## Rotating keys and passwords

**`SECRET_KEY`**: put a new value in `.env` (`openssl rand -base64 48 | tr '+/' '-_' | tr -d '='`), then
`./deploy/opspilot restart backend`. Access tokens (15 minutes) become invalid; refresh cookies and sessions remain,
so browsers simply refresh.

**`CONNECTOR_ENCRYPTION_KEY`** (encrypts connector credentials and, since Module 17, the AI provider keys entered under
Administration > Settings):

```bash
./deploy/opspilot backup --verify
# 1. In .env: move the current key to CONNECTOR_ENCRYPTION_PREVIOUS_KEYS and set a new CONNECTOR_ENCRYPTION_KEY
#      (openssl rand -base64 32)
./deploy/opspilot restart backend
# 2. Re-encrypt everything with the new key
./deploy/opspilot cli rotate-connector-keys
#    -> "Connector credentials re-encrypted ... (N connector(s) changed)."
#    -> "Stored AI provider keys re-encrypted ... (M changed)."
# 3. In .env: empty CONNECTOR_ENCRYPTION_PREVIOUS_KEYS
./deploy/opspilot restart backend
```

Consequences to plan for:

- Between steps 1 and 3 both keys decrypt; new values are written with the new key. The rotation command is
  idempotent: run it again if it reports a failure.
- Module 18 extended `rotate-connector-keys` to the Module 17 `installation_secrets` table. Before this, removing the
  old key after a rotation left administrator-entered AI keys unreadable (Settings showed them as not readable and the
  environment key, if any, was used instead).
- If step 2 reports that a value cannot be decrypted, keep the old key listed: removing it makes that value unreadable.
- **Backups made before the rotation are encrypted with the old key.** Keep the old key (in your vault, not in `.env`)
  as long as you keep those backups. Restoring such a backup requires putting the old key back in
  `CONNECTOR_ENCRYPTION_PREVIOUS_KEYS` and running the rotation again.
- The rotation is audited (`connector_audit_events` for connectors, `admin_audit_events` type `secrets_rotated` for
  AI keys), with counts only.

**`POSTGRES_PASSWORD`**: PostgreSQL keeps the password from its first start, so change it in both places:

```bash
NEW="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 32)"
docker compose -f docker-compose.prod.yml exec -T db sh -c \
  "psql -U \"\$POSTGRES_USER\" -d postgres -c \"ALTER USER \\\"\$POSTGRES_USER\\\" PASSWORD '$NEW'\""
sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$NEW/" .env && unset NEW
./deploy/opspilot restart
```

**AI provider keys**: replace them at the provider, then in `.env` (restart backend) or in Administration > Settings >
AI provider (takes effect at once).

**TLS**: Let's Encrypt and internal certificates renew automatically. For your own files replace them in
`deploy/certs/` and `./deploy/opspilot restart proxy`.

## Recovery implications

- A database backup without the matching `CONNECTOR_ENCRYPTION_KEY` restores everything except stored credentials.
- A database backup without `SECRET_KEY` is fully usable with a new `SECRET_KEY`.
- The `.env` alone holds no business data. Store `.env` and database backups separately, both encrypted.
