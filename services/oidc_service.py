import base64
import hashlib
import hmac
import json
import time
from uuid import UUID
from urllib.parse import urlsplit

import requests
from authlib.integrations.base_client import OAuthError, OpenIDMixin
from authlib.integrations.requests_client import OAuth2Session
from cryptography.fernet import Fernet, InvalidToken
from joserfc.errors import JoseError


DISCOVERY_URLS = {
    "google": "https://accounts.google.com/.well-known/openid-configuration",
    "microsoft": (
        "https://login.microsoftonline.com/common/v2.0/"
        ".well-known/openid-configuration"
    ),
}
TRUSTED_HOSTS = {
    "google": {
        "accounts.google.com",
        "oauth2.googleapis.com",
        "www.googleapis.com",
    },
    "microsoft": {"login.microsoftonline.com"},
}
GOOGLE_ISSUERS = {
    "https://accounts.google.com",
    "accounts.google.com",
}
MICROSOFT_ISSUER_TEMPLATE = (
    "https://login.microsoftonline.com/{tenantid}/v2.0"
)
OIDC_CLOCK_LEEWAY_SECONDS = 60
HTTP_TIMEOUT = (3, 8)


class OIDCError(ValueError):
    pass


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _fernet():
    settings = _oidc_settings()
    try:
        return Fernet(settings["encryption_key"].encode("ascii"))
    except (UnicodeEncodeError, ValueError) as error:
        raise OIDCError("OIDC transaction encryption is unavailable.") from error


def _oidc_settings():
    from flask import current_app

    settings = current_app.extensions.get("oidc_settings", {})
    if not settings:
        raise OIDCError("OIDC is not configured.")
    return settings


def provider_is_enabled(provider):
    from flask import current_app

    return provider in current_app.config.get("OIDC_AVAILABLE_PROVIDERS", ())


def encrypt_transaction_value(value):
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_transaction_value(value):
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (UnicodeEncodeError, InvalidToken, UnicodeDecodeError) as error:
        raise OIDCError("OIDC transaction data is invalid.") from error


def _valid_https_endpoint(url, provider):
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in TRUSTED_HOSTS[provider]
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
    )


def load_provider_metadata(provider):
    if provider not in DISCOVERY_URLS:
        raise OIDCError("Unsupported identity provider.")

    try:
        response = requests.get(
            DISCOVERY_URLS[provider],
            timeout=HTTP_TIMEOUT,
            allow_redirects=False,
        )
        response.raise_for_status()
        metadata = response.json()
    except (requests.RequestException, ValueError) as error:
        raise OIDCError("Identity provider metadata is unavailable.") from error

    if not isinstance(metadata, dict):
        raise OIDCError("Identity provider metadata is invalid.")

    expected_issuer = (
        "https://accounts.google.com"
        if provider == "google"
        else MICROSOFT_ISSUER_TEMPLATE
    )
    if metadata.get("issuer") != expected_issuer:
        raise OIDCError("Identity provider issuer metadata is invalid.")

    for endpoint_name in (
        "authorization_endpoint",
        "token_endpoint",
        "jwks_uri",
    ):
        endpoint = metadata.get(endpoint_name)
        if not isinstance(endpoint, str) or not _valid_https_endpoint(
            endpoint, provider
        ):
            raise OIDCError("Identity provider endpoint is not trusted.")

    algorithms = metadata.get("id_token_signing_alg_values_supported", [])
    if "RS256" not in algorithms:
        raise OIDCError("Identity provider does not advertise RS256.")
    metadata["id_token_signing_alg_values_supported"] = ["RS256"]
    return metadata


class _OIDCRequestsSession(OpenIDMixin, OAuth2Session):
    def __init__(self, provider, client_id, client_secret, redirect_uri, metadata):
        super().__init__(
            client_id=client_id,
            client_secret=client_secret,
            token_endpoint_auth_method="client_secret_post",
            scope="openid",
            redirect_uri=redirect_uri,
            code_challenge_method="S256",
            default_timeout=HTTP_TIMEOUT,
        )
        self.provider = provider
        self.server_metadata = metadata
        self.tenant_id = None

    def load_server_metadata(self):
        return self.server_metadata

    def _get_session(self):
        return OAuth2Session(default_timeout=HTTP_TIMEOUT)

    def fetch_jwk_set(self, force=False):
        jwk_set = super().fetch_jwk_set(force=force)
        keys = [
            key
            for key in jwk_set.get("keys", [])
            if key.get("kty") == "RSA"
            and key.get("use") == "sig"
            and key.get("alg") in (None, "RS256")
        ]
        if not keys:
            raise OIDCError("Identity provider signing keys are unavailable.")
        return {"keys": keys}


def _provider_credentials(provider):
    if not provider_is_enabled(provider):
        raise OIDCError("Identity provider is not enabled.")
    return _oidc_settings()["providers"][provider]


def _new_client(provider, callback_uri):
    credentials = _provider_credentials(provider)
    metadata = load_provider_metadata(provider)
    return _OIDCRequestsSession(
        provider,
        credentials["client_id"],
        credentials["client_secret"],
        callback_uri,
        metadata,
    )


def create_authorization_url(
    provider, callback_uri, state, nonce, code_verifier
):
    client = _new_client(provider, callback_uri)
    url, _ = client.create_authorization_url(
        client.server_metadata["authorization_endpoint"],
        state=state,
        nonce=nonce,
        code_verifier=code_verifier,
        redirect_uri=callback_uri,
        scope="openid",
    )
    return url


def _decode_unverified_token(token):
    if not isinstance(token, str) or len(token) > 16384:
        raise OIDCError("Identity provider token is invalid.")

    parts = token.split(".")
    if len(parts) != 3:
        raise OIDCError("Identity provider token is invalid.")

    decoded = []
    for part in parts[:2]:
        try:
            raw = base64.b64decode(
                part + "=" * (-len(part) % 4),
                altchars=b"-_",
                validate=True,
            )
            value = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as error:
            raise OIDCError("Identity provider token is invalid.") from error
        if not isinstance(value, dict):
            raise OIDCError("Identity provider token is invalid.")
        decoded.append(value)
    return decoded[0], decoded[1]


def _validate_standard_claims(claims, provider, client_id, tenant_id=None):
    issuer = claims.get("iss")
    if provider == "google":
        if issuer not in GOOGLE_ISSUERS:
            raise OIDCError("Identity provider issuer is invalid.")
    else:
        expected_issuer = (
            f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        )
        if issuer != expected_issuer:
            raise OIDCError("Identity provider issuer is invalid.")
        claim_tenant = claims.get("tid")
        try:
            if str(UUID(claim_tenant)) != tenant_id:
                raise OIDCError("Identity provider tenant is invalid.")
        except (TypeError, ValueError, AttributeError) as error:
            raise OIDCError("Identity provider tenant is invalid.") from error

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise OIDCError("Identity provider subject is invalid.")

    audience = claims.get("aud")
    if isinstance(audience, str):
        audiences = [audience]
    elif isinstance(audience, list) and audience:
        audiences = audience
    else:
        audiences = None
    if (
        not isinstance(audiences, list)
        or any(not isinstance(value, str) for value in audiences)
        or client_id not in audiences
        or len(set(audiences)) != len(audiences)
        or any(value != client_id for value in audiences)
    ):
        raise OIDCError("Identity provider audience is invalid.")

    authorized_party = claims.get("azp")
    if authorized_party is not None and authorized_party != client_id:
        raise OIDCError("Identity provider authorized party is invalid.")
    if len(audiences) > 1 and authorized_party != client_id:
        raise OIDCError("Identity provider authorized party is invalid.")

    now = time.time()
    issued_at = claims.get("iat")
    expires_at = claims.get("exp")
    not_before = claims.get("nbf")
    numeric_types = (int, float)
    if (
        isinstance(issued_at, bool)
        or not isinstance(issued_at, numeric_types)
        or issued_at > now + OIDC_CLOCK_LEEWAY_SECONDS
    ):
        raise OIDCError("Identity provider issue time is invalid.")
    if (
        isinstance(expires_at, bool)
        or not isinstance(expires_at, numeric_types)
        or expires_at <= now - OIDC_CLOCK_LEEWAY_SECONDS
    ):
        raise OIDCError("Identity provider expiration is invalid.")
    if not_before is not None and (
        isinstance(not_before, bool)
        or not isinstance(not_before, numeric_types)
        or not_before > now + OIDC_CLOCK_LEEWAY_SECONDS
    ):
        raise OIDCError("Identity provider not-before time is invalid.")

    return issuer, subject


def authenticate_code(provider, callback_uri, code, code_verifier, nonce):
    client = _new_client(provider, callback_uri)
    try:
        token = client.fetch_token(
            client.server_metadata["token_endpoint"],
            grant_type="authorization_code",
            code=code,
            code_verifier=code_verifier,
            redirect_uri=callback_uri,
        )
    except (
        requests.RequestException,
        OAuthError,
        JoseError,
        ValueError,
    ) as error:
        raise OIDCError("Identity provider authorization failed.") from error

    id_token = token.get("id_token")
    header, unverified_claims = _decode_unverified_token(id_token)
    if header.get("alg") != "RS256":
        raise OIDCError("Identity provider signing algorithm is invalid.")
    key_id = header.get("kid")
    if not isinstance(key_id, str) or not key_id:
        raise OIDCError("Identity provider signing key is invalid.")

    credentials = _provider_credentials(provider)
    tenant_id = None
    if provider == "microsoft":
        raw_tenant = unverified_claims.get("tid")
        try:
            tenant_id = str(UUID(raw_tenant))
        except (TypeError, ValueError, AttributeError) as error:
            raise OIDCError("Identity provider tenant is invalid.") from error
        client.tenant_id = tenant_id
        matching_keys = [
            key
            for key in client.fetch_jwk_set().get("keys", [])
            if key.get("kid") == key_id
        ]
        if not matching_keys:
            raise OIDCError("Identity provider signing key is invalid.")

    issuers = (
        GOOGLE_ISSUERS
        if provider == "google"
        else {f"https://login.microsoftonline.com/{tenant_id}/v2.0"}
    )
    try:
        claims = client.parse_id_token(
            token,
            nonce=nonce,
            claims_options={
                "iss": {"values": list(issuers)},
                "nonce": {"essential": True},
            },
            leeway=OIDC_CLOCK_LEEWAY_SECONDS,
        )
    except (OAuthError, JoseError, ValueError) as error:
        raise OIDCError("Identity provider token validation failed.") from error

    if not claims:
        raise OIDCError("Identity provider ID token is missing.")
    issuer, subject = _validate_standard_claims(
        claims,
        provider,
        credentials["client_id"],
        tenant_id,
    )
    return issuer, subject
