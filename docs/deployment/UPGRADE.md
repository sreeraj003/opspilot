# Upgrading and rolling back

## Upgrade procedure

```bash
cd /opt/opspilot
./deploy/opspilot status                       # everything healthy before you start
git fetch --tags && git checkout <new release tag>
./deploy/opspilot upgrade
./deploy/opspilot verify --login <admin email>
```

Read the release notes (`PROJECT_STATUS.md`) first: new required settings and migrations are listed there.

`upgrade` does, in order:

1. Validates the Compose configuration and lists settings present in `.env.production.example` but missing from your
   `.env` (their defaults apply; add them if you want other values).
2. Takes a backup and verifies it with a full test restore (`--skip-backup` only if you just made one).
3. Keeps the running images as `<project>-backend:rollback` and `<project>-frontend:rollback`.
4. Builds the new images (`docker compose build --pull`, which also refreshes the base images).
5. Validates `.env` with the new release (`check-config`). On failure nothing has changed: fix `.env`, run again.
6. Stops the backend (so the old code never runs against a new schema) and runs the migrations in one transaction.
7. Starts the new release and waits for every health check.

Downtime is the migration plus container restart, usually under a minute. Users must sign in again only if
`SECRET_KEY` changed.

**Nothing is deleted**: no volume is removed, and data is only changed by the migrations of the new release.

## When a migration fails

The migration transaction rolls back completely: the schema stays at the old revision. `upgrade` then starts the
previous images automatically (`rollback`), so the old release serves users again. Fix the cause (see
[TROUBLESHOOTING.md](TROUBLESHOOTING.md#migrations)) and run `upgrade` again.

## Rolling back after a successful upgrade

```bash
./deploy/opspilot rollback          # type ROLLBACK
```

- If the new release made **no** schema change, the previous images start directly.
- If it **did** migrate the schema, the previous release refuses to run on it (`migration-status` exit 4) and the
  command stops. Restore the backup taken at the start of the upgrade, then roll back:

  ```bash
  ./deploy/opspilot rollback --yes                         # previous images (they stop at the schema check)
  ./deploy/opspilot restore backups/<pre-upgrade backup>.dump --yes
  ```

  Data written after the upgrade is lost in this case (it stays available in the `_before_restore_` database, see
  [BACKUP_RESTORE.md](BACKUP_RESTORE.md#undo-a-restore)).
- Afterwards check out the previous release tag in git, so the next build uses the matching code.

Alembic downgrade scripts exist for development, but are not used for production rollbacks: several of them drop
tables and data. Restoring the pre-upgrade backup is the supported path.

## Applying only migrations

```bash
./deploy/opspilot migrate            # verified backup, stop backend, migrate, start
./deploy/opspilot cli migration-status
```

## Upgrading PostgreSQL major versions

The stack pins `postgres:16-alpine`; minor updates arrive with `upgrade` (`--pull`). A new major version (for example
17) cannot open a version 16 data directory, so it is a dump and restore, tested on staging first:

1. `./deploy/opspilot backup --verify --with-env` and copy the files off the server.
2. `./deploy/opspilot uninstall --delete-data` (removes the old-format volume; type the confirmation).
3. Change `image: postgres:16-alpine` in `docker-compose.prod.yml` to the new version.
4. `./deploy/opspilot install` (reuses `.env`), then `./deploy/opspilot restore backups/<file>.dump --yes`.
5. `./deploy/opspilot verify --login <admin>`.
