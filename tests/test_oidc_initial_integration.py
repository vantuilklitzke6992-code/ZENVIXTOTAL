import os

from flask import Flask, render_template

import utils.db as db_module
from services.oidc_service import OIDCError, _validate_standard_claims


def test_oidc_tables_and_indexes_are_created_in_temporary_database():
    app = Flask(
        "oidc_schema_test",
        template_folder=str(db_module.BASE_DIR + "/templates"),
    )
    app.config.update(
        APP_ENV="test",
        DATABASE_BACKEND_RESOLVED="sqlite",
    )
    with app.app_context():
        db_module.init_db()
        db = db_module.get_db()
        tables = {
            row["name"]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "external_identities" in tables
        assert "oidc_transactions" in tables
        assert db.execute(
            "SELECT COUNT(*) AS total FROM sqlite_master "
            "WHERE type = 'index' "
            "AND name IN ('idx_external_identities_usuario', "
            "'idx_oidc_transactions_expiry')"
        ).fetchone()["total"] == 2
        db.close()


def test_oidc_audience_validation_rejects_non_string_values():
    claims = {
        "iss": "https://accounts.google.com",
        "sub": "subject-123",
        "aud": ["client-id", 123],
        "azp": "client-id",
        "iat": 1,
        "exp": 4100000000,
    }
    try:
        _validate_standard_claims(claims, "google", "client-id")
    except OIDCError:
        return
    raise AssertionError("audience inválida foi aceita")


def test_login_social_controls_render_only_enabled_providers():
    app = Flask(
        "oidc_template_test",
        template_folder=str(db_module.BASE_DIR + "/templates"),
    )
    app.config.update(
        SECRET_KEY="test-only",
        ASSET_VERSION="test",
        OIDC_AVAILABLE_PROVIDERS=("google",),
    )

    with app.test_request_context("/login"):
        from utils.security import generate_csrf_token

        html = render_template(
            "auth/login.html",
            csrf_token=generate_csrf_token(),
        )
        assert "/auth/oidc/google" in html
        assert "Integração Microsoft não configurada" in html
