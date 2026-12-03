"""Central environment classification used by security and database setup."""
import os


ENV_ALIASES = {
    "dev": "development",
    "development": "development",
    "local": "development",
    "test": "test",
    "testing": "test",
    "stage": "staging",
    "staging": "staging",
    "prod": "production",
    "production": "production",
}


def normalize_app_env(raw):
    normalized = (raw or "").strip().lower()
    return ENV_ALIASES.get(normalized, "unknown")


def get_app_env():
    raw = os.getenv("APP_ENV", os.getenv("FLASK_ENV", "development"))
    return normalize_app_env(raw)


def is_local_env():
    return get_app_env() in {"development", "test"}


def is_protected_env():
    # Unknown environments fail closed.
    return get_app_env() not in {"development", "test"}
