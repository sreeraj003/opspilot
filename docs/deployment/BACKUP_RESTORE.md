# Backup and restore

## What to back up

| Item | Where | How | Needed for |
| --- | --- | --- | --- |
| Application database | `<project>_postgres_data` volume | `./deploy/opspilot backup` (`pg_dump`, custom format) | Everything: users, roles, permissions, schemas, connectors (encrypted credentials), questions, SQL, results, answers, charts, export records, audit, settings |
| `.env` | installation folder | `backup --with-env`, or copy it to your vault once and after every change | Decrypting stored credentials (`CONNECTOR_ENCRYPTION_KEY`), connecting to the database |
| Export files | `<project>_export_data` volume | `backup --with-exports` (optional) | Only downloads that have not expired yet (default 24 h); exports can be generated again |
| TLS material | `<project>_caddy_data` volume | not needed | Let's Encrypt and internal certificates are re-issued automatically (internal CA: users must trust the new root) |
| Code | git tag | `git describe --tags` is recorded in each backup's `.meta` file | Rebuilding the same release |

Backups are written to `BACKUP_DIR` (default `./backups`, mode 700, files 600). Each backup is
`<project>-<UTC time>.dump` plus `.dump.sha256` and `.meta` (time, project, schema revision, release, PostgreSQL
version). Copy them off the server: a backup on the same disk does not survive a disk failure.

## Taking backups

```bash
./deploy/opspilot backup                       # database only
./deploy/opspilot backup --verify              # plus checksum and a full test restore
./deploy/opspilot backup --verify --prune      # plus removal of backups older than BACKUP_RETENTION_DAYS
./deploy/opspilot backup --with-exports --with-env
```

`pg_dump` takes a consistent snapshot while the application keeps running. `migrate` and `upgrade` take a verified
backup automatically before touching the schema.

Schedule a daily backup with cron (as the user that runs OpsPilot):

```cron
15 2 * * * cd /opt/opspilot && ./deploy/opspilot backup --verify --prune >> /var/log/opspilot-backup.log 2>&1
```

and copy `BACKUP_DIR` to another system afterwards (for example `rsync -a --chmod=go-rwx backups/ backup-host:/srv/opspilot/`).
Backup pruning only happens with `--prune`; nothing is deleted otherwise.

## Verifying backups

```bash
./deploy/opspilot verify-backup backups/opspilot-prod-20261201T021500Z.dump
```

1. Compares the SHA-256 checksum (detects damaged or altered files).
2. Reads the archive's table of contents with `pg_restore --list`.
3. Restores it completely into a temporary database (`opspilot_verify_<random>`) inside the running PostgreSQL
   container, counts the tables and reads the schema revision, then drops the temporary database.

Do a full restore test on a separate staging server regularly (for example quarterly): install OpsPilot there with the
production `.env` copy, restore the latest backup, `./deploy/opspilot verify --login <admin>` and check that a
connector test passes (proves the encryption key matches).

## Restoring

```bash
./deploy/opspilot restore backups/opspilot-prod-20261201T021500Z.dump
```

Type `RESTORE` to confirm (or pass `--yes` in scripts). The command:

1. Starts PostgreSQL if needed and verifies the backup (checksum and test restore); stops on any problem.
2. Takes a safety backup of the current data (`--no-safety-backup` skips it).
3. Stops the proxy and backend, restores into a new database `<db>_restoring_<time>`; on failure the current database
   is left untouched and the application restarted.
4. Renames the current database to `<db>_before_restore_<time>` (**kept, not dropped**) and the restored one to `<db>`.
5. Runs migrations (a backup from an older release is brought up to this release) and starts everything.

When the restored data looks right, free the space of the previous database (the command prints the exact name):

```bash
docker compose -f docker-compose.prod.yml exec db sh -c 'dropdb -U "$POSTGRES_USER" opspilot_before_restore_20261201063205'
```

### Undo a restore

While `<db>_before_restore_<time>` exists:

```bash
docker compose -f docker-compose.prod.yml stop proxy backend
docker compose -f docker-compose.prod.yml exec -T db sh -c 'psql -U "$POSTGRES_USER" -d postgres \
  -c "ALTER DATABASE \"$POSTGRES_DB\" RENAME TO \"${POSTGRES_DB}_restored_unwanted\"" \
  -c "ALTER DATABASE \"opspilot_before_restore_20261201063205\" RENAME TO \"$POSTGRES_DB\""'
./deploy/opspilot start
```

### Restoring onto a new server (disaster recovery)

1. Install Docker and check out the **same release** (see the backup's `.meta`, `release=`).
2. Copy the saved `.env` into the folder (`chmod 600 .env`) and the backup files into `backups/`.
3. `./deploy/opspilot install` (uses the existing `.env`, creates an empty schema).
4. `./deploy/opspilot restore backups/<file>.dump --yes`.
5. Point DNS to the new server; `./deploy/opspilot verify --login <admin>`.

Without the original `.env`, generate a new one (`init-env`), restore, then re-enter connector credentials and AI keys
(they cannot be decrypted with a new key). `POSTGRES_PASSWORD` in a new `.env` matches the new, empty PostgreSQL volume.

## Retention and storage

- Database growth comes mainly from audit tables, AI usage records and query results. Module 12 result rows expire
  after `AI_SQL_EXEC_RESULT_RETENTION_MINUTES`; audit and usage retention periods are set in Administration > Settings >
  Retention (Module 17; empty keeps forever) and applied every `AUDIT_RETENTION_INTERVAL_SECONDS`.
- Export files expire after `EXPORT_RETENTION_HOURS` and are cleaned every `EXPORT_CLEANUP_INTERVAL_SECONDS`.
- Check volume sizes with `docker system df -v | grep <project>`.
- Retention policies are the only automatic deletions; no deployment command deletes customer data, except
  `uninstall --delete-data` after explicit confirmation.
