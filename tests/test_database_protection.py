import runpy
from pathlib import Path

import pytest
from flask import Flask

import utils.db as db_module
from utils.app_init import app, configure_security_settings


@pytest.mark.parametrize("app_env", ["production", "prod", "staging", "qa", ""])
def test_protected_environments_require_postgres(monkeypatch, app_env):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_BACKEND", raising=False)

    with pytest.raises(RuntimeError) as error:
        db_module.validate_database_config()

    assert "Configuracao de PostgreSQL" in str(error.value)
    assert "DATABASE_URL" not in str(error.value)


@pytest.mark.parametrize("backend", ["sqlite"])
@pytest.mark.parametrize("app_env", ["production", "staging"])
def test_sqlite_cannot_bypass_protected_environment(monkeypatch, app_env, backend):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("DATABASE_BACKEND", backend)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost/db")

    with pytest.raises(RuntimeError, match="SQLite"):
        db_module.validate_database_config()


def test_force_sqlite_cannot_bypass_protected_environment(monkeypatch):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", True)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost/db")
    monkeypatch.delenv("DATABASE_BACKEND", raising=False)

    with pytest.raises(RuntimeError, match="SQLite"):
        db_module.validate_database_config()


@pytest.mark.parametrize(
    "database_url",
    [
        "",
        "sqlite:///database.db",
        "mysql://user:secret@localhost/db",
        "postgresql://",
        "postgresql:///db",
    ],
)
def test_protected_environment_rejects_invalid_urls(monkeypatch, database_url):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_BACKEND", raising=False)
    monkeypatch.setenv("DATABASE_URL", database_url)

    with pytest.raises(RuntimeError) as error:
        db_module.validate_database_config()

    message = str(error.value)
    assert "DATABASE_URL" not in message
    assert "secret" not in message


@pytest.mark.parametrize("app_env", ["dev", "development", "test", "testing"])
def test_local_and_test_environments_can_use_sqlite(monkeypatch, app_env):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_BACKEND", raising=False)

    assert db_module.resolve_database_config() == "sqlite"


def test_valid_postgres_url_resolves_postgres(monkeypatch):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:secret@neon-host.example/db",
    )
    monkeypatch.delenv("DATABASE_BACKEND", raising=False)

    assert db_module.resolve_database_config() == "postgres"


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://db.example:invalid/database",
        "postgresql://db.example:65536/database",
        "postgresql://db.example:0/database",
        "postgresql://db.example/",
        "postgresql://db.example",
        "postgresql://bad_host.example/database",
    ],
)
def test_postgres_url_rejects_invalid_port_host_or_database(database_url):
    assert not db_module._valid_postgres_url(database_url)


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://db.example:5432/database",
        "postgres://db.example/database",
    ],
)
def test_postgres_url_accepts_valid_url_with_or_without_port(database_url):
    assert db_module._valid_postgres_url(database_url)


def test_unknown_backend_is_rejected(monkeypatch):
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DATABASE_BACKEND", "mysql")

    with pytest.raises(RuntimeError, match="DATABASE_BACKEND"):
        db_module.validate_database_config()


def test_error_messages_do_not_include_credentials(monkeypatch):
    secret_url = "postgresql://audit_user:audit_secret@localhost/audit_db"
    monkeypatch.setattr(db_module, "FORCE_SQLITE", False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", secret_url)

    # Development accepts a valid URL; use a malformed URL to exercise an error.
    monkeypatch.setenv("DATABASE_URL", "postgresql://audit_user:audit_secret@")
    with pytest.raises(RuntimeError) as error:
        db_module.validate_database_config()

    message = str(error.value)
    assert "audit_user" not in message
    assert "audit_secret" not in message
    assert "audit_db" not in message


def test_flask_app_keeps_resolved_backend_consistent(monkeypatch):
    assert app.config["DATABASE_BACKEND_RESOLVED"] == "sqlite"

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:secret@localhost/db",
    )
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")

    with app.app_context():
        assert not db_module.using_postgres()


def test_validation_failure_prevents_init_and_admin(monkeypatch):
    calls = []

    def fail_validation():
        raise RuntimeError("Validacao bloqueada")

    def record_init():
        calls.append("init_db")

    def record_admin():
        calls.append("ensure_admin_user")

    monkeypatch.setattr(
        db_module,
        "validate_database_config",
        fail_validation,
    )
    monkeypatch.setattr(db_module, "init_db", record_init)
    monkeypatch.setattr(db_module, "ensure_admin_user", record_admin)

    app_init_path = Path(__file__).resolve().parents[1] / "utils" / "app_init.py"
    with pytest.raises(RuntimeError, match="Validacao bloqueada"):
        runpy.run_path(str(app_init_path), run_name="test_app_init_validation")

    assert calls == []


def test_postgres_url_is_frozen_in_app_config(monkeypatch):
    import psycopg

    first_url = "postgresql://first-user:first-secret@first-host/first-db"
    postgres_app = Flask("postgres-url-frozen-test")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", first_url)
    (
        postgres_app.config["DATABASE_BACKEND_RESOLVED"],
        postgres_app.config["DATABASE_URL_RESOLVED"],
    ) = db_module.validate_database_config()
    connect_calls = []

    class FakeConnection:
        def close(self):
            pass

    def fake_connect(dsn, **kwargs):
        connect_calls.append(dsn)
        return FakeConnection()

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://changed-user:changed-secret@changed-host/changed-db",
    )

    with postgres_app.app_context():
        db_module.get_db()
        db_module.close_db()

    assert connect_calls == [
        first_url
    ]


def test_postgres_connect_is_sanitized(monkeypatch):
    import psycopg

    postgres_app = Flask("postgres-sanitized-test")
    postgres_app.config["DATABASE_BACKEND_RESOLVED"] = "postgres"
    postgres_app.config["DATABASE_URL_RESOLVED"] = (
        "postgresql://audit_user:audit_secret@private-host/audit_db"
    )

    def fail_connect(*args, **kwargs):
        raise psycopg.OperationalError(
            "host=private-host user=audit_user password=audit_secret"
        )

    monkeypatch.setattr(psycopg, "connect", fail_connect)

    with postgres_app.app_context():
        with pytest.raises(RuntimeError) as error:
            db_module.get_db()

    message = str(error.value)
    assert message == "Falha ao conectar ao PostgreSQL configurado."
    assert "audit_user" not in message
    assert "audit_secret" not in message
    assert "private-host" not in message


def test_postgres_connection_is_closed(monkeypatch):
    import psycopg

    postgres_app = Flask("postgres-close-test")
    postgres_app.config["DATABASE_BACKEND_RESOLVED"] = "postgres"
    postgres_app.config["DATABASE_URL_RESOLVED"] = (
        "postgresql://user:secret@localhost/db"
    )

    class FakeConnection:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    fake_connection = FakeConnection()
    connect_calls = []

    def fake_connect(*args, **kwargs):
        connect_calls.append((args, kwargs))
        return fake_connection

    monkeypatch.setattr(psycopg, "connect", fake_connect)

    with postgres_app.app_context():
        db_module.get_db()
        assert len(connect_calls) == 1
        db_module.close_db()

    assert fake_connection.closed


def test_two_postgres_apps_keep_independent_urls(monkeypatch):
    import psycopg

    first_url = "postgresql://first-user:first-pass@first-host.example/first_db"
    second_url = "postgresql://second-user:second-pass@second-host.example/second_db"
    first_app = Flask("first-postgres-instance")
    first_app.config["DATABASE_BACKEND_RESOLVED"] = "postgres"
    first_app.config["DATABASE_URL_RESOLVED"] = first_url

    second_app = Flask("second-postgres-instance")
    second_app.config["DATABASE_BACKEND_RESOLVED"] = "postgres"
    second_app.config["DATABASE_URL_RESOLVED"] = second_url

    connect_calls = []
    fake_connections = []

    class FakeConnection:
        def close(self):
            pass

    def fake_connect(*args, **kwargs):
        connect_calls.append((args, kwargs))
        connection = FakeConnection()
        fake_connections.append(connection)
        return connection

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://environment-user:environment-pass@environment-host.example/environment_db",
    )

    with first_app.app_context():
        assert db_module.using_postgres()
        db_module.get_db()
        db_module.close_db()

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://changed-user:changed-pass@changed-host.example/changed_db",
    )

    with second_app.app_context():
        assert db_module.using_postgres()
        db_module.get_db()
        db_module.close_db()

    assert [args[0][0] for args in connect_calls] == [first_url, second_url]
    assert len(fake_connections) == 2


def test_production_without_secret_key_fails_clearly():
    flask_app = Flask("missing-secret-test")

    with pytest.raises(RuntimeError, match="SECRET_KEY é obrigatória em produção"):
        configure_security_settings(
            flask_app,
            "production",
            "",
            "https://zenvix.example",
        )


def test_production_rejects_wildcard_socket_origin():
    flask_app = Flask("wildcard-origin-test")

    with pytest.raises(RuntimeError, match="SOCKET_ALLOWED_ORIGINS"):
        configure_security_settings(flask_app, "production", "test-secret", "*")


def test_production_session_cookie_security_settings():
    flask_app = Flask("production-cookie-test")

    configure_security_settings(
        flask_app,
        "production",
        "test-secret",
        "https://zenvix.example,https://www.zenvix.example",
    )

    assert flask_app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert flask_app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert flask_app.config["SESSION_COOKIE_SECURE"] is True
