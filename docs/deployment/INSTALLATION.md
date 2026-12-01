# Installing OpsPilot AI on a Linux server

Each company runs its **own, completely independent** OpsPilot installation: its own server (or virtual machine),
its own PostgreSQL database, its own secrets and its own administrator. There is no central service, licence server,
shared database or tenant switch, and installations never exchange data. The only outbound connections an
installation makes are the ones its administrators configure: the AI provider and the company API connector.

This guide installs the production stack defined in [`docker-compose.prod.yml`](../../docker-compose.prod.yml)
with the management script [`deploy/opspilot`](../../deploy/opspilot). Related guides:
[PRODUCTION.md](PRODUCTION.md) (architecture and operations), [ENVIRONMENT.md](ENVIRONMENT.md) (every setting),
[SECURITY.md](SECURITY.md), [BACKUP_RESTORE.md](BACKUP_RESTORE.md), [UPGRADE.md](UPGRADE.md),
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## 1. Requirements

| | Minimum | Recommended |
| --- | --- | --- |
| OS | 64-bit Linux with systemd (Ubuntu 22.04/24.04, Debian 12, RHEL/Rocky/Alma 9) | |
| CPU / memory | 2 vCPU / 4 GB | 4 vCPU / 8 GB (large exports run in the backend) |
| Disk | 20 GB free for Docker | SSD; size for database growth and backups (keep backups on another disk too) |
| Software | Docker Engine 24+, Docker Compose v2.20+, `curl`, `git` | |
| Network | A DNS name for the server; inbound TCP 443 (and 80 for redirects / Let's Encrypt) from users | |
| Outbound | Only if used: the AI provider (e.g. `integrate.api.nvidia.com:443`), your company API, Let's Encrypt | |

Install Docker from Docker's own repository (distribution packages are often too old):
<https://docs.docker.com/engine/install/>. On Ubuntu, for example:

```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update && sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker      # start now and at every boot
```

Run OpsPilot as a dedicated administrator account that may use Docker (`sudo usermod -aG docker <user>`, then log in
again), or as root. Membership of the `docker` group is equivalent to root access: grant it only to server
administrators.

## 2. Get the code

```bash
sudo mkdir -p /opt/opspilot && sudo chown "$USER" /opt/opspilot
git clone https://github.com/sreeraj003/opspilot.git /opt/opspilot
cd /opt/opspilot
git checkout <release tag>          # a tagged release, not a moving branch
```

Without git access, copy a release archive to `/opt/opspilot` instead. Everything below runs from this folder.

## 3. Check prerequisites

```bash
./deploy/opspilot check
```

It checks the OS, Docker Engine and Compose versions, that the daemon is reachable and enabled at boot, free disk and
memory, required tools, and that ports 80 and 443 are free. Failures stop the installation; warnings do not.

## 4. Install

```bash
./deploy/opspilot install --domain opspilot.company.com --tls admin@company.com
```

`--tls` chooses the certificate:

| Value | When |
| --- | --- |
| `admin@company.com` (any e-mail) | Public DNS name and ports 80/443 reachable from the internet: free Let's Encrypt certificate, renewed automatically. |
| `internal` | Internal networks without public DNS: the proxy issues a certificate from its own CA. Distribute that CA to users' browsers (step 6). |
| `"/certs/fullchain.pem /certs/privkey.pem"` | Your company's certificate: copy the PEM files into `deploy/certs/` first (`chmod 600` the key). |

Without options the command asks interactively. The installer then:

1. Creates `.env` from `.env.production.example` with mode `600` and **generates** `POSTGRES_PASSWORD`, `SECRET_KEY`
   and `CONNECTOR_ENCRYPTION_KEY` from `/dev/urandom`. It never overwrites an existing `.env`.
2. Validates the Compose configuration.
3. Builds the backend and frontend images locally (`docker compose build --pull`). Images contain no secrets.
4. Starts PostgreSQL and runs the one-shot `migrate` service (`alembic upgrade head`).
5. Starts the backend, frontend and reverse proxy and waits until every health check passes.

**Immediately store a copy of `.env` in your password manager or vault.** It is the only place the keys exist; see
[SECURITY.md](SECURITY.md#what-to-keep-safe).

Optional settings (AI provider, connector hosts, limits) can be added to `.env` now or later, followed by
`./deploy/opspilot restart`. See [ENVIRONMENT.md](ENVIRONMENT.md).

Behind a TLS-intercepting corporate proxy the image build cannot verify certificates. Put the proxy's CA certificate
(PEM) on the server and set `BUILD_CA_FILE=/path/to/ca.pem` in `.env` before installing; it is passed to the build as
a BuildKit secret and is never stored in an image.

## 5. Create the first administrator

The first administrator uses the existing secure bootstrap (Module 03): it works only while no installation
administrator exists, runs on the server only, and reads the password hidden from the terminal.

```bash
./deploy/opspilot create-admin
```

There is no default account and no default password. For unattended provisioning the same command reads
`OPSPILOT_ADMIN_EMAIL`, `OPSPILOT_ADMIN_FULL_NAME` and `OPSPILOT_ADMIN_PASSWORD` with `--no-input`:

```bash
read -r -s -p "Password: " OPSPILOT_ADMIN_PASSWORD; echo
docker compose -f docker-compose.prod.yml exec -e OPSPILOT_ADMIN_EMAIL=owner@company.com \
  -e OPSPILOT_ADMIN_FULL_NAME="Jane Owner" -e OPSPILOT_ADMIN_PASSWORD="$OPSPILOT_ADMIN_PASSWORD" \
  backend python -m app.cli create-admin --no-input
unset OPSPILOT_ADMIN_PASSWORD
```

Never put the administrator password in `.env`: the production Compose file blanks it in the backend container anyway.

## 6. Verify

```bash
./deploy/opspilot verify                      # containers, configuration, schema, exposure, HTTPS, headers, auth
./deploy/opspilot verify --login owner@company.com   # additionally signs in (password asked hidden)
```

With `--tls internal`, browsers need the proxy's root certificate. Export it and install it in your clients' trust
store (group policy, MDM or manually):

```bash
docker compose -f docker-compose.prod.yml exec proxy cat /data/caddy/pki/authorities/local/root.crt > opspilot-root-ca.crt
```

Then open `https://<your domain>` and sign in.

## 7. Daily operation

| Task | Command |
| --- | --- |
| Status (containers, schema, database) | `./deploy/opspilot status` |
| Start / stop (data is kept) | `./deploy/opspilot start` / `./deploy/opspilot stop` |
| Restart after editing `.env` | `./deploy/opspilot restart` (or `restart backend`) |
| Logs | `./deploy/opspilot logs` / `./deploy/opspilot logs backend` |
| Administration command | `./deploy/opspilot cli <command>` (`reset-password`, `sync-permissions`, `rotate-connector-keys`, `check-config`, `migration-status`) |
| Backup | `./deploy/opspilot backup --verify` (schedule it: [BACKUP_RESTORE.md](BACKUP_RESTORE.md)) |
| Upgrade | [UPGRADE.md](UPGRADE.md) |

The plain Compose equivalents work too, for example `docker compose -f docker-compose.prod.yml ps`.

**After a server restart** Docker starts the containers again on its own (`restart: unless-stopped`; Docker enabled at
boot). The backend waits for PostgreSQL (`DATABASE_WAIT_SECONDS`) and checks the schema before serving; the proxy
starts serving once its own health check passes. Containers stopped with `./deploy/opspilot stop` stay stopped until
`start`.

## 8. Several installations on one host

Supported but uncommon (normally each company has its own server). Give each installation its own folder, its own
`.env` with a different `OPSPILOT_PROJECT_NAME` and different `HTTP_PORT`/`HTTPS_PORT` (or `PROXY_BIND_ADDRESS` on
different IP addresses). Volumes, networks and containers are prefixed with the project name and never shared.

## 9. Uninstall

```bash
./deploy/opspilot uninstall
```

Removes the containers, networks and locally built images after you type `UNINSTALL`. **All data volumes are kept**
(`<project>_postgres_data`, `<project>_export_data`, `<project>_caddy_data`), so `./deploy/opspilot install` brings the
installation back with its data.

To delete the data as well:

```bash
./deploy/opspilot backup --verify --with-env      # optional final copy, store it safely
./deploy/opspilot uninstall --delete-data
```

> **Warning: permanent data deletion.** `--delete-data` removes the PostgreSQL volume (every user, role, permission,
> connector, schema, question, query, answer, chart, export record, audit record and setting), the export files and the
> TLS certificates. It cannot be undone. You must type `DELETE <project name>`; a final database backup is taken first
> when the database is running. Backups in `BACKUP_DIR` and the `.env` file are **not** deleted: remove them yourself
> once you no longer need them (they contain data and secrets), for example `shred -u .env && rm -rf backups/`.
