import os
from urllib.parse import urlsplit

from cryptography.fernet import Fernet


PROVIDER_VARIABLES = {
    "google": ("GOOGLE_OIDC_CLIENT_ID", "GOOGLE_OIDC_CLIENT_SECRET"),
    "microsoft": (
        "MICROSOFT_OIDC_CLIENT_ID",
        "MICROSOFT_OIDC_CLIENT_SECRET",
    ),
}


def _configured_value(name):
    return os.getenv(name, "").strip()


def _validate_base_url(value, protected):
    parsed = urlsplit(value)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise RuntimeError("OIDC_PUBLIC_BASE_URL inválida.")

    local_hosts = {"localhost", "127.0.0.1", "::1"}
    is_local_http = (
        parsed.scheme == "http"
        and parsed.hostname.lower() in local_hosts
        and not protected
    )
    if parsed.scheme != "https" and not is_local_http:
        raise RuntimeError("OIDC_PUBLIC_BASE_URL deve usar HTTPS.")

    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def configure_oidc(app):
    enabled_value = _configured_value("OIDC_ENABLED").lower()
    if enabled_value not in {"", "0", "false", "no", "off", "1", "true", "yes", "on"}:
        raise RuntimeError("OIDC_ENABLED deve ser booleano.")

    requested = enabled_value in {"1", "true", "yes", "on"}
    credentials = {}
    for provider, (client_id_name, client_secret_name) in PROVIDER_VARIABLES.items():
        client_id = _configured_value(client_id_name)
        client_secret = _configured_value(client_secret_name)
        if bool(client_id) != bool(client_secret):
            raise RuntimeError(
                f"As duas credenciais OIDC de {provider} devem ser configuradas."
            )
        if client_id and client_secret:
            credentials[provider] = {
                "client_id": client_id,
                "client_secret": client_secret,
            }

    app.config["OIDC_AVAILABLE_PROVIDERS"] = ()
    if not requested:
        app.extensions["oidc_settings"] = {}
        return

    if not credentials:
        raise RuntimeError(
            "OIDC_ENABLED requer credenciais válidas de ao menos um provedor."
        )

    base_url = _configured_value("OIDC_PUBLIC_BASE_URL")
    encryption_key = _configured_value("OIDC_TRANSACTION_ENCRYPTION_KEY")
    if not base_url or not encryption_key:
        raise RuntimeError(
            "OIDC requer OIDC_PUBLIC_BASE_URL e "
            "OIDC_TRANSACTION_ENCRYPTION_KEY."
        )

    protected = app.config.get("APP_ENV") not in {
        "dev",
        "development",
        "test",
        "testing",
    }
    base_url = _validate_base_url(base_url, protected)
    try:
        Fernet(encryption_key.encode("ascii"))
    except (UnicodeEncodeError, ValueError) as error:
        raise RuntimeError(
            "OIDC_TRANSACTION_ENCRYPTION_KEY não é uma chave Fernet válida."
        ) from error

    app.extensions["oidc_settings"] = {
        "base_url": base_url,
        "encryption_key": encryption_key,
        "providers": credentials,
    }
    app.config["OIDC_AVAILABLE_PROVIDERS"] = tuple(credentials)
