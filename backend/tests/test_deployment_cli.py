"""Module 18: deployment commands (check-config, wait-for-database) and the production .env template."""

import re
from pathlib import Path

import pytest

from app.cli import operations
from app.cli.__main__ import build_parser
from app.core.config import Settings
from tests.conftest import BACKEND_DIR, PRODUCTION_BASE, UNREACHABLE_DATABASE_URL

REPO_DIR = BACKEND_DIR.parent
DB_PASSWORD = "Zq7mV2pL9xR4tN8wB3yH"


def _load(**values: object) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_check_config_prints_a_summary_without_secrets(capsys: pytest.CaptureFixture[str]) -> None:
    assert operations.check_config(load=lambda: _load(**PRODUCTION_BASE)) == operations.EXIT_OK

    output = capsys.readouterr().out
    assert "Configuration is valid." in output
    assert "production" in output
    assert re.search(r"Credential encryption key +set", output)
    for secret in (PRODUCTION_BASE["secret_key"], PRODUCTION_BASE["connector_encryption_key"], DB_PASSWORD, "@db:"):
        assert str(secret) not in output


def test_check_config_names_problems_but_never_values(capsys: pytest.CaptureFixture[str]) -> None:
    unsafe = {**PRODUCTION_BASE, "secret_key": "changeme-" + "q" * 40, "database_url": "postgresql://u:hunter2@db/x"}

    assert operations.check_config(load=lambda: _load(**unsafe)) == operations.EXIT_INVALID

    error = capsys.readouterr().err
    assert "Configuration is invalid" in error
    assert "SECRET_KEY looks like a placeholder" in error
    assert "database password" in error
    assert "hunter2" not in error and "changeme-qqq" not in error


def test_quiet_check_prints_nothing_when_valid(capsys: pytest.CaptureFixture[str]) -> None:
    assert operations.check_config(quiet=True, load=lambda: _load(**PRODUCTION_BASE)) == operations.EXIT_OK
    assert capsys.readouterr().out == ""


def test_wait_for_database_gives_up_without_revealing_the_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(operations, "_sync_database_url", lambda: UNREACHABLE_DATABASE_URL)

    assert operations.wait_for_database(0, interval_seconds=0) == operations.EXIT_INVALID

    error = capsys.readouterr().err
    assert "not ready" in error
    assert "not-a-real-password" not in error and "127.0.0.1" not in error


def test_deployment_commands_are_registered() -> None:
    parser = build_parser()
    assert parser.parse_args(["check-config", "--quiet"]).quiet is True
    assert parser.parse_args(["wait-for-database", "--timeout", "5"]).timeout == 5
    assert parser.parse_args(["migration-status"]).command == "migration-status"


def _template_keys(path: Path) -> set[str]:
    return set(re.findall(r"^([A-Z][A-Z0-9_]*)=", path.read_text(encoding="utf-8"), re.M))


# Set by docker-compose.prod.yml for the backend (or unused there), so not configurable in .env.
_COMPOSE_MANAGED = {"APP_ENV", "APP_DEBUG", "APP_HOST", "APP_PORT", "DATABASE_URL", "EXPORT_STORAGE_DIR"}


def test_production_template_documents_every_setting() -> None:
    keys = _template_keys(REPO_DIR / ".env.production.example")
    missing = {name.upper() for name in Settings.model_fields} - _COMPOSE_MANAGED - keys
    assert not missing, f"Add to .env.production.example: {sorted(missing)}"


def test_development_template_documents_every_setting() -> None:
    keys = _template_keys(REPO_DIR / ".env.example")
    missing = {name.upper() for name in Settings.model_fields} - keys
    assert not missing, f"Add to .env.example: {sorted(missing)}"


def test_production_template_ships_no_secret_values() -> None:
    text = (REPO_DIR / ".env.production.example").read_text(encoding="utf-8")
    for key in ("POSTGRES_PASSWORD", "SECRET_KEY", "CONNECTOR_ENCRYPTION_KEY", "CONNECTOR_ENCRYPTION_PREVIOUS_KEYS",
                "NVIDIA_API_KEY", "OPENAI_COMPATIBLE_API_KEY"):
        assert re.search(rf"^{key}=$", text, re.M), f"{key} must be empty in the template"


def test_production_compose_never_publishes_database_or_backend() -> None:
    compose = (REPO_DIR / "docker-compose.prod.yml").read_text(encoding="utf-8")
    services = re.split(r"^  (?=[a-z]+:\n)", compose.split("\nservices:\n", 1)[1].split("\nnetworks:\n", 1)[0], flags=re.M)
    published = {block.split(":", 1)[0] for block in services if "\n    ports:" in block}
    assert published == {"proxy"}
    assert "internal: true" in compose
    assert 'RUN_MIGRATIONS: "false"' in compose
