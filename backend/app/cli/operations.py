"""Deployment commands (Module 18) used by the container entrypoint and the ``deploy/opspilot`` script.

    python -m app.cli check-config          # validate the configuration; print a summary without secrets
    python -m app.cli wait-for-database     # block until the application database accepts connections
    python -m app.cli migration-status      # compare the database schema revision with this release

None of these commands print a secret, a connection URL or a host name.
"""

import sys
import time
from dataclasses import dataclass
from enum import IntEnum
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError
from sqlalchemy import create_engine, pool, text

if TYPE_CHECKING:
    from app.core.config import Settings

EXIT_OK = 0
EXIT_INVALID = 1


class MigrationExit(IntEnum):
    CURRENT = 0
    ERROR = 1
    PENDING = 3
    # The database holds a revision this release does not know: it was migrated by a newer release.
    UNKNOWN_REVISION = 4


BACKEND_DIR = Path(__file__).resolve().parents[2]


def _format_validation_error(error: ValidationError) -> list[str]:
    # Settings use hide_input_in_errors=True, so messages never contain the submitted value.
    lines = []
    for item in error.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in item.get("loc", ()) if part != "__root__")
        message = str(item.get("msg", "invalid value")).removeprefix("Value error, ")
        lines.append(f"  - {location.upper() + ': ' if location else ''}{message}")
    return lines


def check_config(*, quiet: bool = False, load: "Callable[[], Settings] | None" = None) -> int:
    """Load the settings exactly as the application does and report problems by setting name."""
    from app.core.config import Settings

    try:
        settings = load() if load is not None else Settings()
    except ValidationError as error:
        print("Configuration is invalid:", file=sys.stderr)
        for line in _format_validation_error(error):
            print(line, file=sys.stderr)
        print("Fix the values in .env (see docs/deployment/ENVIRONMENT.md) and start again.", file=sys.stderr)
        return EXIT_INVALID
    if quiet:
        return EXIT_OK
    from app.ai.config.provider_config import ProviderConfigService

    active_ai = ProviderConfigService(settings).active()
    rows = [
        ("Environment", settings.app_env.value),
        ("Debug", "on" if settings.app_debug else "off"),
        ("Application database", "configured" if settings.database_configured else "not configured"),
        ("Token signing key", "set" if settings.secret_key else "not set (temporary key per start)"),
        ("Credential encryption key", "set" if settings.connector_encryption_key else "not set"),
        (
            "Retired encryption keys",
            "present (finish the rotation)" if settings.connector_encryption_previous_keys else "none",
        ),
        ("Secure cookies", "yes" if settings.cookie_secure else "no"),
        ("Allowed browser origins", str(len(settings.cors_origins))),
        ("Connector allowed hosts", str(len(settings.connector_allowed_hosts))),
        ("Connector private networks", str(len(settings.connector_allowed_private_networks))),
        (
            "AI provider (environment)",
            f"{active_ai.name}, " + ("configured" if active_ai.configured else "not configured"),
        ),
        ("Export storage", "configured directory" if settings.export_storage_dir else "system temporary directory"),
    ]
    width = max(len(name) for name, _ in rows)
    print("Configuration is valid.")
    for name, value in rows:
        print(f"  {name.ljust(width)}  {value}")
    if not active_ai.configured:
        print("  Note: AI features stay unavailable until a provider key and model are configured "
              "(environment or Administration > Settings > AI provider).")
    if not settings.connector_allowed_hosts:
        print("  Note: no connector host is allowed yet (CONNECTOR_ALLOWED_HOSTS).")
    return EXIT_OK


def _sync_database_url() -> str | None:
    from app.core.config import get_settings

    settings = get_settings()
    return settings.database_url.get_secret_value() if settings.database_url is not None else None


def wait_for_database(timeout_seconds: float, *, interval_seconds: float = 2.0) -> int:
    """Retry ``SELECT 1`` until it succeeds or the timeout passes. Errors are reported by type only."""
    url = _sync_database_url()
    if url is None:
        print("DATABASE_URL is not set; nothing to wait for.", file=sys.stderr)
        return EXIT_INVALID
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 5})
    deadline = time.monotonic() + timeout_seconds
    last_error = "none"
    try:
        while True:
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                print("Application database is ready.")
                return EXIT_OK
            except Exception as exc:  # any driver or network failure: retry until the deadline
                last_error = type(exc).__name__
            if time.monotonic() >= deadline:
                print(
                    f"Application database not ready after {timeout_seconds:.0f}s (last error: {last_error}).",
                    file=sys.stderr,
                )
                return EXIT_INVALID
            time.sleep(interval_seconds)
    finally:
        engine.dispose()


@dataclass(frozen=True)
class MigrationState:
    current: tuple[str, ...]
    heads: tuple[str, ...]
    known: bool

    @property
    def up_to_date(self) -> bool:
        return self.known and set(self.current) == set(self.heads)


def read_migration_state(url: str) -> MigrationState:
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    heads = tuple(script.get_heads())
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            current = tuple(MigrationContext.configure(connection).get_current_heads())
    finally:
        engine.dispose()
    known_revisions = {revision.revision for revision in script.walk_revisions()}
    return MigrationState(current=current, heads=heads, known=all(rev in known_revisions for rev in current))


def migration_status() -> int:
    url = _sync_database_url()
    if url is None:
        print("DATABASE_URL is not set.", file=sys.stderr)
        return MigrationExit.ERROR
    try:
        state = read_migration_state(url)
    except Exception as exc:
        print(f"Could not read the schema revision ({type(exc).__name__}).", file=sys.stderr)
        return MigrationExit.ERROR
    current = ", ".join(state.current) or "empty database"
    print(f"Database revision: {current}")
    print(f"Release revision:  {', '.join(state.heads)}")
    if not state.known:
        print(
            "The database was migrated by a newer OpsPilot release. Run that release, or restore the backup taken "
            "before the upgrade (see docs/deployment/UPGRADE.md). Never downgrade the code alone.",
            file=sys.stderr,
        )
        return MigrationExit.UNKNOWN_REVISION
    if not state.up_to_date:
        print("Migrations are pending. Run: ./deploy/opspilot migrate", file=sys.stderr)
        return MigrationExit.PENDING
    print("Schema is up to date.")
    return MigrationExit.CURRENT
