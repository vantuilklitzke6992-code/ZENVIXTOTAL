import json
import secrets
import time
import uuid

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from services.oidc_service import (
    OIDCError,
    authenticate_code,
    create_authorization_url,
    decrypt_transaction_value,
    digest,
    encrypt_transaction_value,
    provider_is_enabled,
)
from utils.db import get_db, integrity_error_types
from utils.presence import online_users
from utils.security import validate_csrf_token


oidc_bp = Blueprint("oidc", __name__, url_prefix="/auth/oidc")
TRANSACTION_TTL_SECONDS = 600
LINK_CONFIRMATION_TTL_SECONDS = 300
BROWSER_COOKIE_PREFIX = "oidc_browser_"
PROVIDERS = {"google", "microsoft"}


def _audit(event, provider, outcome, reason=None, user_id=None):
    current_app.logger.info(
        "oidc_security_event %s",
        json.dumps(
            {
                "event": event,
                "provider": provider,
                "outcome": outcome,
                "reason": reason,
                "user_id": user_id,
                "correlation_id": uuid.uuid4().hex,
            },
            separators=(",", ":"),
        ),
    )


def _callback_uri(provider):
    settings = current_app.extensions["oidc_settings"]
    return (
        settings["base_url"]
        + f"/auth/oidc/{provider}/callback"
    )


def _browser_cookie_name(state_hash):
    return BROWSER_COOKIE_PREFIX + state_hash[:24]


def _create_transaction(provider, purpose, user_id=None, auth_version=None):
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    browser_binding = secrets.token_urlsafe(32)
    now = int(time.time())
    db = get_db()
    db.execute(
        "DELETE FROM oidc_transactions "
        "WHERE expires_at < ? AND confirmation_expires_at IS NULL",
        (now - 86400,),
    )
    cursor = db.execute(
        "INSERT INTO oidc_transactions "
        "(purpose, usuario_id, provider, state_hash, nonce_hash, "
        "nonce_ciphertext, code_verifier_ciphertext, browser_binding_hash, "
        "auth_version, redirect_key, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (
            purpose,
            user_id,
            provider,
            digest(state),
            digest(nonce),
            encrypt_transaction_value(nonce),
            encrypt_transaction_value(code_verifier),
            digest(browser_binding),
            auth_version,
            purpose,
            now,
            now + TRANSACTION_TTL_SECONDS,
        ),
    )
    transaction_id = cursor.fetchone()["id"]
    db.commit()
    return state, nonce, code_verifier, browser_binding, transaction_id


def _set_browser_cookie(response, state, value):
    state_hash = digest(state)
    response.set_cookie(
        _browser_cookie_name(state_hash),
        value,
        max_age=TRANSACTION_TTL_SECONDS,
        httponly=True,
        secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")),
        samesite="Lax",
        path="/",
    )


def _clear_browser_cookie(response, state_hash):
    response.delete_cookie(
        _browser_cookie_name(state_hash),
        httponly=True,
        secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")),
        samesite="Lax",
        path="/",
    )


def _rate_limit_identifier(identifier, limit):
    from routes.auth import (
        LOGIN_ACCOUNT_LIMIT,
        LOGIN_PAIR_LIMIT,
        _record_login_attempt,
    )

    rate_keys, counts = _record_login_attempt(
        get_db(), identifier, request.remote_addr or "unknown"
    )
    if counts[0] > min(limit, LOGIN_ACCOUNT_LIMIT) or counts[1] > LOGIN_PAIR_LIMIT:
        return None
    return rate_keys


def _clear_rate_limit(rate_keys):
    if rate_keys:
        db = get_db()
        db.execute(
            "DELETE FROM login_rate_limits WHERE key_hash IN (?, ?)",
            rate_keys,
        )
        db.commit()


def _consume_transaction(provider, state, browser_binding):
    if not browser_binding:
        return None

    now = int(time.time())
    return get_db().execute(
        "UPDATE oidc_transactions SET consumed_at = ? "
        "WHERE state_hash = ? AND provider = ? "
        "AND browser_binding_hash = ? AND consumed_at IS NULL "
        "AND expires_at > ? "
        "RETURNING id, purpose, usuario_id, provider, nonce_hash, "
        "nonce_ciphertext, code_verifier_ciphertext, auth_version, "
        "redirect_key",
        (
            now,
            digest(state),
            provider,
            digest(browser_binding),
            now,
        ),
    ).fetchone()


def _role_redirect(user_type):
    if user_type == "cliente":
        return url_for("dashboard_cliente")
    if user_type == "profissional":
        return url_for("dashboard_profissional")
    if user_type == "empresa":
        return url_for("dashboard_empresa")
    return url_for("public.home")


def _establish_login(user):
    db = get_db()
    user_id = user["id"]
    session.clear()
    session["user_id"] = user_id
    session["user_name"] = user["nome"]
    session["user_type"] = user["tipo"]
    session["approval_status"] = user["approval_status"]
    session["auth_version"] = int(user["auth_version"] or 0)
    online_users.add(user_id)
    db.execute(
        "UPDATE usuarios SET status_online = ?, "
        "ultimo_acesso = datetime('now') WHERE id = ?",
        ("online", user_id),
    )
    db.commit()


def _callback_error(provider, state_hash=None, message=None):
    _audit("callback", provider, "denied", message)
    flash(
        "Não foi possível concluir o acesso externo. "
        "Tente novamente ou use e-mail e senha.",
        "error",
    )
    response = redirect(url_for("auth.login"))
    if state_hash:
        _clear_browser_cookie(response, state_hash)
    return response


@oidc_bp.get("/<provider>")
def start_login(provider):
    if provider not in PROVIDERS:
        abort(404)
    if not provider_is_enabled(provider):
        abort(404)
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    rate_keys = _rate_limit_identifier(
        f"oidc-login:{provider}", limit=30
    )
    if not rate_keys:
        abort(429)

    try:
        callback_uri = _callback_uri(provider)
        state, nonce, verifier, browser_binding, _transaction_id = (
            _create_transaction(provider, "login")
        )
        authorization_url = create_authorization_url(
            provider, callback_uri, state, nonce, verifier
        )
    except OIDCError:
        _audit("login.start", provider, "failed", "provider_unavailable")
        flash(
            "O acesso externo está temporariamente indisponível.",
            "error",
        )
        return redirect(url_for("auth.login"))

    response = redirect(authorization_url)
    _set_browser_cookie(response, state, browser_binding)
    _audit("login.start", provider, "started")
    return response


@oidc_bp.post("/<provider>/link")
def start_link(provider):
    if provider not in PROVIDERS:
        abort(404)
    if not provider_is_enabled(provider):
        abort(404)
    if not validate_csrf_token():
        abort(400)

    user_id = session.get("user_id")
    if not user_id:
        flash("Faça login para vincular um provedor.", "error")
        return redirect(url_for("auth.login"))

    db = get_db()
    user = db.execute(
        "SELECT id, tipo, senha, approval_status, auth_version "
        "FROM usuarios WHERE id = ?",
        (user_id,),
    ).fetchone()
    if (
        not user
        or user["approval_status"] != "Ativo"
        or user["tipo"] == "admin"
        or int(user["auth_version"] or 0)
        != int(session.get("auth_version", -1))
    ):
        abort(403)

    rate_keys = _rate_limit_identifier(
        f"oidc-link:{user_id}", limit=5
    )
    if not rate_keys:
        abort(429)

    password = request.form.get("current_password", "")
    if not user["senha"] or not password or not check_password_hash(
        user["senha"], password
    ):
        _audit("identity.link.reauthentication", provider, "failed", "invalid_password", user_id)
        flash("A senha atual não confere.", "error")
        return redirect(url_for("oidc.methods"))

    _clear_rate_limit(rate_keys)
    try:
        callback_uri = _callback_uri(provider)
        state, nonce, verifier, browser_binding, _transaction_id = (
            _create_transaction(
                provider,
                "link",
                user_id=user_id,
                auth_version=int(user["auth_version"] or 0),
            )
        )
        authorization_url = create_authorization_url(
            provider, callback_uri, state, nonce, verifier
        )
    except OIDCError:
        _audit("identity.link.start", provider, "failed", "provider_unavailable", user_id)
        flash(
            "Não foi possível iniciar a vinculação. Tente novamente.",
            "error",
        )
        return redirect(url_for("oidc.methods"))

    response = redirect(authorization_url)
    _set_browser_cookie(response, state, browser_binding)
    _audit("identity.link.start", provider, "started", user_id=user_id)
    return response


@oidc_bp.get("/<provider>/callback")
def callback(provider):
    if provider not in PROVIDERS:
        abort(404)

    states = request.args.getlist("state")
    if len(states) != 1 or not states[0] or len(states[0]) > 256:
        return _callback_error(provider, message="invalid_state")

    state = states[0]
    state_hash = digest(state)
    binding_cookie = request.cookies.get(_browser_cookie_name(state_hash))
    transaction = _consume_transaction(provider, state, binding_cookie)
    if not transaction:
        return _callback_error(provider, state_hash, "expired_or_replayed")

    db = get_db()
    db.commit()
    try:
        nonce = decrypt_transaction_value(transaction["nonce_ciphertext"])
        if not hmac_compare_digest(digest(nonce), transaction["nonce_hash"]):
            raise OIDCError("OIDC nonce transaction mismatch.")
        verifier = decrypt_transaction_value(
            transaction["code_verifier_ciphertext"]
        )
    except OIDCError:
        return _callback_error(provider, state_hash, "invalid_transaction")

    provider_errors = request.args.getlist("error")
    if provider_errors:
        if len(provider_errors) != 1:
            return _callback_error(provider, state_hash, "invalid_provider_response")
        _audit(
            "authorization.cancelled"
            if provider_errors[0] == "access_denied"
            else "authorization.failed",
            provider,
            "denied",
            "provider_error",
            transaction["usuario_id"],
        )
        flash(
            "Autorização cancelada. Você pode tentar novamente ou "
            "continuar com e-mail e senha.",
            "error",
        )
        response = redirect(
            url_for("oidc.methods")
            if transaction["purpose"] == "link"
            else url_for("auth.login")
        )
        _clear_browser_cookie(response, state_hash)
        return response

    codes = request.args.getlist("code")
    if len(codes) != 1 or not codes[0] or len(codes[0]) > 4096:
        return _callback_error(provider, state_hash, "invalid_code")

    try:
        issuer, subject = authenticate_code(
            provider,
            _callback_uri(provider),
            codes[0],
            verifier,
            nonce,
        )
    except OIDCError:
        _audit("token.validation", provider, "failed", "invalid_or_unavailable")
        return _callback_error(provider, state_hash, "token_rejected")

    if transaction["purpose"] == "login":
        if session.get("user_id"):
            return _callback_error(provider, state_hash, "session_changed")
        identity = db.execute(
            "SELECT usuario_id FROM external_identities "
            "WHERE issuer = ? AND subject = ?",
            (issuer, subject),
        ).fetchone()
        if not identity:
            _audit("login.identity_unmatched", provider, "denied")
            flash(
                "Esta identidade ainda não está vinculada. "
                "Crie uma conta com e-mail e senha e vincule o provedor "
                "após entrar.",
                "error",
            )
            response = redirect(url_for("auth.login"))
            _clear_browser_cookie(response, state_hash)
            return response

        user = db.execute(
            "SELECT id, nome, tipo, approval_status, auth_version "
            "FROM usuarios WHERE id = ?",
            (identity["usuario_id"],),
        ).fetchone()
        if (
            not user
            or user["approval_status"] != "Ativo"
            or user["tipo"] == "admin"
        ):
            _audit(
                "login.account_denied",
                provider,
                "denied",
                "inactive_or_restricted",
                identity["usuario_id"],
            )
            flash(
                "Não foi possível concluir o acesso externo. "
                "Tente novamente ou use e-mail e senha.",
                "error",
            )
            response = redirect(url_for("auth.login"))
            _clear_browser_cookie(response, state_hash)
            return response

        now = int(time.time())
        db.execute(
            "UPDATE external_identities SET last_used_at = ? "
            "WHERE issuer = ? AND subject = ?",
            (now, issuer, subject),
        )
        _establish_login(user)
        _audit("login.success", provider, "success", user_id=user["id"])
        response = redirect(_role_redirect(user["tipo"]))
        _clear_browser_cookie(response, state_hash)
        return response

    if transaction["purpose"] != "link":
        return _callback_error(provider, state_hash, "unsupported_purpose")

    user_id = transaction["usuario_id"]
    user = db.execute(
        "SELECT id, approval_status, auth_version FROM usuarios WHERE id = ?",
        (user_id,),
    ).fetchone()
    if (
        not user
        or not session.get("user_id")
        or int(session["user_id"]) != int(user_id)
        or user["approval_status"] != "Ativo"
        or int(user["auth_version"] or 0)
        != int(transaction["auth_version"] or -1)
        or int(session.get("auth_version", -1))
        != int(transaction["auth_version"] or -1)
    ):
        return _callback_error(provider, state_hash, "account_session_changed")

    candidate_exists = db.execute(
        "SELECT usuario_id FROM external_identities "
        "WHERE issuer = ? AND subject = ?",
        (issuer, subject),
    ).fetchone()
    if candidate_exists:
        _audit(
            "identity.link.conflict",
            provider,
            "denied",
            "already_linked",
            user_id,
        )
        flash("Esta identidade não pode ser vinculada.", "error")
        response = redirect(url_for("oidc.methods"))
        _clear_browser_cookie(response, state_hash)
        return response

    now = int(time.time())
    db.execute(
        "UPDATE oidc_transactions SET "
        "nonce_ciphertext = '', code_verifier_ciphertext = '', "
        "candidate_issuer_ciphertext = ?, "
        "candidate_subject_ciphertext = ?, confirmation_expires_at = ? "
        "WHERE id = ? AND purpose = 'link' AND usuario_id = ? "
        "AND consumed_at IS NOT NULL "
        "AND confirmation_consumed_at IS NULL",
        (
            encrypt_transaction_value(issuer),
            encrypt_transaction_value(subject),
            now + LINK_CONFIRMATION_TTL_SECONDS,
            transaction["id"],
            user_id,
        ),
    )
    db.commit()
    session["oidc_link_confirmation_id"] = transaction["id"]
    _audit(
        "identity.link.confirmation_required",
        provider,
        "pending",
        user_id=user_id,
    )
    flash(
        "Confirme a vinculação do provedor para concluir.",
        "success",
    )
    response = redirect(url_for("oidc.methods"))
    _clear_browser_cookie(response, state_hash)
    return response


def hmac_compare_digest(left, right):
    import hmac

    return hmac.compare_digest(left, right)


@oidc_bp.get("/methods")
def methods():
    user_id = session.get("user_id")
    if not user_id:
        flash("Faça login para gerenciar os métodos de acesso.", "error")
        return redirect(url_for("auth.login"))

    db = get_db()
    user = db.execute(
        "SELECT id, tipo, approval_status, auth_version "
        "FROM usuarios WHERE id = ?",
        (user_id,),
    ).fetchone()
    if (
        not user
        or user["approval_status"] != "Ativo"
        or user["tipo"] == "admin"
    ):
        abort(403)

    identities = db.execute(
        "SELECT provider, created_at, last_used_at "
        "FROM external_identities WHERE usuario_id = ? "
        "ORDER BY created_at",
        (user_id,),
    ).fetchall()
    pending = None
    pending_id = session.get("oidc_link_confirmation_id")
    if pending_id:
        now = int(time.time())
        pending = db.execute(
            "SELECT id, provider FROM oidc_transactions "
            "WHERE id = ? AND purpose = 'link' AND usuario_id = ? "
            "AND confirmation_consumed_at IS NULL "
            "AND confirmation_expires_at > ? "
            "AND candidate_issuer_ciphertext IS NOT NULL",
            (pending_id, user_id, now),
        ).fetchone()
        if not pending:
            session.pop("oidc_link_confirmation_id", None)

    return render_template(
        "auth/identity_methods.html",
        identities=identities,
        pending_confirmation=pending,
        available_providers=current_app.config.get(
            "OIDC_AVAILABLE_PROVIDERS", ()
        ),
    )


@oidc_bp.post("/methods/unlink")
def unlink_identity():
    if not validate_csrf_token():
        abort(400)

    user_id = session.get("user_id")
    provider = request.form.get("provider", "")
    password = request.form.get("current_password", "")
    if not user_id or provider not in PROVIDERS:
        abort(400)

    db = get_db()
    user = db.execute(
        "SELECT id, senha, approval_status, auth_version "
        "FROM usuarios WHERE id = ?",
        (user_id,),
    ).fetchone()
    if (
        not user
        or user["approval_status"] != "Ativo"
        or int(user["auth_version"] or 0)
        != int(session.get("auth_version", -1))
    ):
        abort(403)
    if not user["senha"] or not password or not check_password_hash(
        user["senha"], password
    ):
        _audit("identity.unlink.reauthentication", provider, "failed", "invalid_password", user_id)
        flash("A senha atual não confere.", "error")
        return redirect(url_for("oidc.methods"))

    identity_count = db.execute(
        "SELECT COUNT(*) AS total FROM external_identities "
        "WHERE usuario_id = ?",
        (user_id,),
    ).fetchone()["total"]
    provider_count = db.execute(
        "SELECT COUNT(*) AS total FROM external_identities "
        "WHERE usuario_id = ? AND provider = ?",
        (user_id, provider),
    ).fetchone()["total"]
    if provider_count == 0:
        flash("Este provedor não está vinculado.", "error")
        return redirect(url_for("oidc.methods"))
    if identity_count <= 1 and not user["senha"]:
        flash("Não é seguro remover o último método de acesso.", "error")
        return redirect(url_for("oidc.methods"))

    db.execute(
        "DELETE FROM external_identities "
        "WHERE usuario_id = ? AND provider = ?",
        (user_id, provider),
    )
    db.commit()
    _audit("identity.unlinked", provider, "success", user_id=user_id)
    flash("Provedor desvinculado da sua conta.", "success")
    return redirect(url_for("oidc.methods"))


@oidc_bp.post("/methods/confirm")
def confirm_link():
    if not validate_csrf_token():
        abort(400)
    user_id = session.get("user_id")
    transaction_id = request.form.get("transaction_id", type=int)
    if not user_id or not transaction_id:
        abort(400)

    db = get_db()
    user = db.execute(
        "SELECT id, tipo, approval_status, auth_version "
        "FROM usuarios WHERE id = ?",
        (user_id,),
    ).fetchone()
    now = int(time.time())
    if (
        not user
        or user["approval_status"] != "Ativo"
        or user["tipo"] == "admin"
        or int(user["auth_version"] or 0)
        != int(session.get("auth_version", -1))
    ):
        abort(403)

    pending = db.execute(
        "UPDATE oidc_transactions SET confirmation_consumed_at = ? "
        "WHERE id = ? AND purpose = 'link' AND usuario_id = ? "
        "AND auth_version = ? AND consumed_at IS NOT NULL "
        "AND confirmation_consumed_at IS NULL "
        "AND confirmation_expires_at > ? "
        "AND candidate_issuer_ciphertext IS NOT NULL "
        "AND candidate_subject_ciphertext IS NOT NULL "
        "RETURNING id, provider, candidate_issuer_ciphertext, "
        "candidate_subject_ciphertext",
        (
            now,
            transaction_id,
            user_id,
            int(user["auth_version"] or 0),
            now,
        ),
    ).fetchone()
    if not pending:
        flash("A confirmação expirou. Inicie a vinculação novamente.", "error")
        return redirect(url_for("oidc.methods"))

    try:
        issuer = decrypt_transaction_value(
            pending["candidate_issuer_ciphertext"]
        )
        subject = decrypt_transaction_value(
            pending["candidate_subject_ciphertext"]
        )
        db.execute(
            "INSERT INTO external_identities "
            "(usuario_id, provider, issuer, subject, created_at, last_used_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                user_id,
                pending["provider"],
                issuer,
                subject,
                now,
                now,
            ),
        )
        db.execute(
            "UPDATE oidc_transactions SET "
            "candidate_issuer_ciphertext = NULL, "
            "candidate_subject_ciphertext = NULL "
            "WHERE id = ?",
            (pending["id"],),
        )
        db.commit()
    except OIDCError:
        db.rollback()
        _audit(
            "identity.link.confirmation",
            pending["provider"],
            "failed",
            "invalid_transaction",
            user_id,
        )
        flash("Não foi possível vincular esta identidade.", "error")
        return redirect(url_for("oidc.methods"))
    except integrity_error_types():
        db.rollback()
        _audit(
            "identity.link.conflict",
            pending["provider"],
            "denied",
            "identity_unique_constraint",
            user_id,
        )
        flash("Esta identidade não pode ser vinculada.", "error")
        return redirect(url_for("oidc.methods"))

    session.pop("oidc_link_confirmation_id", None)
    _audit(
        "identity.linked",
        pending["provider"],
        "success",
        user_id=user_id,
    )
    flash("Provedor vinculado à sua conta.", "success")
    return redirect(url_for("oidc.methods"))
