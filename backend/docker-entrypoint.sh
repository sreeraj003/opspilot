#!/bin/sh
# OpsPilot AI backend entrypoint (Module 18).
#
#   serve    (default) validate configuration, wait for the database, apply or
#            check migrations, then run the API server.
#   migrate  validate configuration, wait for the database, apply migrations
#            and exit. Used by the one-shot "migrate" service in production.
#   anything else is executed as given (for example: python -m app.cli create-admin).
#
# RUN_MIGRATIONS=true (default, development Compose) applies migrations on
# start. Production sets it to false: migrations then run only in the
# controlled "migrate" step, and the server refuses to start while the schema
# does not match this release.
set -eu

wait_seconds="${DATABASE_WAIT_SECONDS:-90}"

prepare() {
    python -m app.cli check-config --quiet
    python -m app.cli wait-for-database --timeout "$wait_seconds"
}

case "${1:-serve}" in
    serve)
        prepare
        if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
            alembic upgrade head
        else
            python -m app.cli migration-status
        fi
        # One worker: rate limits, execution approvals and background runners
        # live in this process (see docs/deployment/PRODUCTION.md).
        # Proxy headers are trusted only from FORWARDED_ALLOW_IPS (default:
        # none but loopback). Production trusts the reverse proxy network only.
        exec uvicorn app.main:app \
            --host 0.0.0.0 --port 8000 --workers 1 \
            --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
            --no-server-header --timeout-keep-alive 15 --timeout-graceful-shutdown 30
        ;;
    migrate)
        prepare
        echo "Applying database migrations..."
        alembic upgrade head
        python -m app.cli migration-status
        ;;
    *)
        exec "$@"
        ;;
esac
