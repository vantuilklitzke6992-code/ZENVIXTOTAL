import os
import secrets
import webbrowser
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from flask import Flask
from flask_socketio import SocketIO

from utils.db import (
    ensure_admin_user,
    init_db,
    validate_database_config,
)
from utils.security import generate_csrf_token
from utils.presence import online_users
from utils.environment import get_app_env, is_protected_env, normalize_app_env
from utils.oidc_config import configure_oidc
from routes import auth_bp, public_bp
from routes.oidc import oidc_bp


BASE_DIR = os.path.abspath(
    os.path.dirname(os.path.dirname(__file__))
)

load_dotenv(os.path.join(BASE_DIR, ".env"))

UPLOAD_FOLDER = os.path.join(
    BASE_DIR,
    "static",
    "uploads"
)
PRIVATE_UPLOAD_FOLDER = os.path.abspath(os.getenv(
    "PRIVATE_UPLOAD_FOLDER",
    os.path.join(BASE_DIR, "instance", "uploads_privados"),
))
STATIC_FOLDER = os.path.abspath(os.path.join(BASE_DIR, "static"))
try:
    private_folder_is_static = (
        os.path.commonpath([PRIVATE_UPLOAD_FOLDER, STATIC_FOLDER])
        == STATIC_FOLDER
    )
except ValueError:
    private_folder_is_static = False
if private_folder_is_static:
    raise RuntimeError("PRIVATE_UPLOAD_FOLDER deve ficar fora de static/.")

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}

ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@example.com")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")
ADMIN_USER_TYPE = "admin"

PORT = int(os.getenv("PORT", "5000"))
APP_ENV = get_app_env()
DEVELOPMENT = APP_ENV == "development"
_debug_requested = os.getenv("FLASK_DEBUG", "1" if DEVELOPMENT else "0").lower() in {"1", "true", "yes", "on"}
if is_protected_env() and _debug_requested:
    raise RuntimeError("FLASK_DEBUG nao pode ser habilitado em ambiente protegido.")
DEBUG = DEVELOPMENT and _debug_requested


def configure_security_settings(flask_app, app_env, secret_key, socket_origins):
    normalized_env = normalize_app_env(app_env)
    is_protected = normalized_env not in {"dev", "development", "test", "testing"}
    resolved_secret = (secret_key or "").strip()

    if not resolved_secret:
        if is_protected:
            raise RuntimeError("SECRET_KEY é obrigatória em produção.")
        resolved_secret = secrets.token_hex(32)
        print(
            "AVISO: SECRET_KEY vazia fora de produção; "
            "foi gerada uma chave aleatória para esta execução."
        )

    flask_app.secret_key = resolved_secret
    flask_app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=normalized_env not in {"development", "test"},
    )

    origins = [
        origin.strip()
        for origin in (socket_origins or "").split(",")
        if origin.strip()
    ]
    if is_protected and (not origins or "*" in origins):
        raise RuntimeError(
            "SOCKET_ALLOWED_ORIGINS deve conter domínios explícitos em produção."
        )
    return origins or "*"


app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)

app.config["ASSET_VERSION"] = "1.12"
app.config["APP_ENV"] = APP_ENV
SOCKET_ALLOWED_ORIGINS = configure_security_settings(
    app,
    APP_ENV,
    os.getenv("SECRET_KEY"),
    os.getenv("SOCKET_ALLOWED_ORIGINS"),
)
(
    app.config["DATABASE_BACKEND_RESOLVED"],
    app.config["DATABASE_URL_RESOLVED"],
) = validate_database_config()
app.config["TEMPLATES_AUTO_RELOAD"] = DEVELOPMENT
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0 if DEVELOPMENT else 31536000
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["PRIVATE_UPLOAD_FOLDER"] = PRIVATE_UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
configure_oidc(app)

socketio = SocketIO(
    app,
    cors_allowed_origins=SOCKET_ALLOWED_ORIGINS,
    async_mode="threading" if DEVELOPMENT else None,
)

app.register_blueprint(public_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(oidc_bp)


@app.context_processor
def inject_online_users():
    return {"online_users": online_users}


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": generate_csrf_token()}


@app.template_filter("brl")
def format_brl(value):
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return value if value is not None else ""

    formatted = f"R$ {amount:,.2f}"

    return (
        formatted
        .replace(",", "X")
        .replace(".", ",")
        .replace("X", ".")
    )


@app.template_filter("brasil_datetime")
def format_brasil_datetime(value):
    if not value:
        return ""

    try:
        dt = datetime.strptime(
            value,
            "%Y-%m-%d %H:%M:%S"
        )

        dt = dt.replace(tzinfo=timezone.utc)

        dt = dt.astimezone(
            ZoneInfo("America/Sao_Paulo")
        )

        return dt.strftime("%d/%m/%Y %H:%M")

    except (TypeError, ValueError):
        return value


def open_browser(port=PORT):
    webbrowser.open(
        f"http://127.0.0.1:{port}/"
    )


if os.getenv("ZENVIX_SKIP_STARTUP_INIT") != "1":
    with app.app_context():
        init_db()
        ensure_admin_user()
