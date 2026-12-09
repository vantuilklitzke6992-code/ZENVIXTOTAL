from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    current_app,
)
from werkzeug.security import generate_password_hash, check_password_hash
from utils.db import get_db
from utils.security import validate_csrf_token
from utils.presence import online_users
from utils.uploads import inspect_upload
import json
import os
import re
import hashlib
import hmac
import time
from functools import lru_cache

auth_bp = Blueprint("auth", __name__)
INITIAL_REGISTRATION_CITY = "São Gabriel da Palha"
LOGIN_WINDOW_SECONDS = 900
LOGIN_ACCOUNT_LIMIT = 15
LOGIN_PAIR_LIMIT = 7


def _login_rate_keys(email, source):
    secret = str(current_app.secret_key).encode("utf-8")
    account = hmac.new(
        secret, f"account:{email}".encode("utf-8"), hashlib.sha256
    ).hexdigest()
    account_source = hmac.new(
        secret, f"source:{email}:{source}".encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return account, account_source


def _record_login_attempt(db, email, source):
    """Persist an account and account/source counter, shared across workers."""
    now = int(time.time())
    account_key, pair_key = _login_rate_keys(email, source)
    counts = []
    for key in (account_key, pair_key):
        row = db.execute(
            "INSERT INTO login_rate_limits (key_hash, window_started, attempts) "
            "VALUES (?, ?, 1) ON CONFLICT(key_hash) DO UPDATE SET "
            "attempts = CASE WHEN window_started < ? THEN 1 ELSE attempts + 1 END, "
            "window_started = CASE WHEN window_started < ? THEN ? ELSE window_started END "
            "RETURNING attempts",
            (key, now, now - LOGIN_WINDOW_SECONDS, now - LOGIN_WINDOW_SECONDS, now),
        ).fetchone()
        counts.append(row["attempts"])
    db.execute(
        "DELETE FROM login_rate_limits WHERE window_started < ?",
        (now - 86400,),
    )
    db.commit()
    return (account_key, pair_key), counts


def _normalize_document(value, digit_count, formatted_pattern):
    if re.fullmatch(rf"[0-9]{{{digit_count}}}", value):
        return value
    if re.fullmatch(formatted_pattern, value):
        return re.sub(r"[^0-9]", "", value)
    return None


def _is_valid_phone(value):
    return bool(
        re.fullmatch(r"[0-9]{10,11}", value)
        or re.fullmatch(r"\([0-9]{2}\) [0-9]{4,5}-[0-9]{4}", value)
    )


def _registration_error_redirect(form_data, tipo, current_step):
    session["cadastro_form_data"] = form_data
    session["cadastro_tipo"] = tipo
    session["cadastro_current_step"] = current_step
    return redirect(url_for("auth.cadastro"))


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in {
        "png",
        "jpg",
        "jpeg",
        "pdf",
    }


def allowed_image_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in {
        "png",
        "jpg",
        "jpeg",
    }


def has_nonempty_upload(file_storage):
    if not file_storage or not file_storage.filename.strip():
        return False

    stream = file_storage.stream

    try:
        current_position = stream.tell()
        stream.seek(0, os.SEEK_END)
        has_content = stream.tell() > 0
        stream.seek(current_position)
        return has_content
    except (OSError, ValueError):
        return False


def save_uploaded_file(file_storage, file_validator=allowed_file, private=False):
    if not file_storage or file_storage.filename == "":
        return None

    if not file_validator(file_storage.filename):
        return None

    allowed_extensions = (
        {"png", "jpg", "jpeg", "pdf"}
        if file_validator is allowed_file
        else {"png", "jpg", "jpeg"}
    )
    upload = inspect_upload(file_storage, allowed_extensions)
    if not upload:
        return None
    filename, mimetype, content = upload

    if private:
        return filename, mimetype, content

    upload_folder = current_app.config.get("UPLOAD_FOLDER")

    if not upload_folder:
        return None

    os.makedirs(upload_folder, exist_ok=True)
    filepath = os.path.join(upload_folder, filename)
    with open(filepath, "wb") as uploaded_file:
        uploaded_file.write(content)

    return filename


def get_brazilian_location_data():
    base_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), os.pardir)
    )

    data_path = os.path.join(
        base_dir,
        "static",
        "data",
        "brazilian_locations.json",
    )

    try:
        modified_time = os.stat(data_path).st_mtime_ns
    except OSError:
        return {}

    return _read_brazilian_location_data(data_path, modified_time)


@lru_cache(maxsize=1)
def _read_brazilian_location_data(data_path, _modified_time):
    try:
        with open(data_path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (TypeError, ValueError, OSError):
        return {}


@auth_bp.route("/cadastro", methods=["GET", "POST"], endpoint="cadastro")
def cadastro():
    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return redirect(url_for("auth.cadastro"))

        tipo = request.form.get("tipo", "cliente")

        if tipo not in {"cliente", "profissional", "empresa"}:
            flash("Tipo de cadastro inválido.", "error")
            return redirect(url_for("auth.cadastro"))

        nome = request.form.get("nome", "").strip()
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")
        confirm_senha = request.form.get("confirm_senha", "")
        telefone = request.form.get("telefone", "").strip()
        estado = request.form.get("estado", "").strip()
        cidade = request.form.get("cidade", "").strip()
        bairro = request.form.get("bairro", "").strip()
        bio = request.form.get("bio", "").strip()
        especialidade = request.form.get("especialidade", "").strip()
        cpf = request.form.get("cpf", "").strip()
        empresa_nome = request.form.get("empresa_nome", "").strip()
        cnpj = request.form.get("cnpj", "").strip()

        documento = request.files.get("documento")
        documento_empresa = request.files.get("documento_empresa")
        foto_perfil_file = request.files.get("foto_perfil")
        logo_empresa_file = request.files.get("logo_empresa")

        form_data = {
            "tipo": tipo,
            "nome": nome,
            "email": email,
            "telefone": telefone,
            "estado": estado,
            "cidade": cidade,
            "bairro": bairro,
            "bio": bio,
            "especialidade": especialidade,
            "cpf": cpf,
            "empresa_nome": empresa_nome,
            "cnpj": cnpj,
        }

        current_step = 2

        if cidade.casefold() != INITIAL_REGISTRATION_CITY.casefold():
            form_data["cidade"] = INITIAL_REGISTRATION_CITY
            flash(
                "Nesta fase, os cadastros estão disponíveis apenas em "
                f"{INITIAL_REGISTRATION_CITY}.",
                "error",
            )
            return _registration_error_redirect(
                form_data, tipo, current_step=3
            )

        cidade = INITIAL_REGISTRATION_CITY

        if not nome or not email or not senha or not confirm_senha:
            flash("Preencha os dados obrigatórios da conta.", "error")
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if "@" not in email or "." not in email:
            flash("Informe um e-mail válido.", "error")
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if senha != confirm_senha:
            flash("As senhas não conferem.", "error")
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        db = get_db()

        existing = db.execute(
            "SELECT * FROM usuarios WHERE email = ?",
            (email,),
        ).fetchone()

        if existing:
            flash(
                "Este e-mail já está em uso. Faça login ou use outro e-mail.",
                "error",
            )
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if tipo == "cliente":
            if not estado or not cidade or not telefone:
                current_step = 3
                flash(
                    "Preencha estado, cidade e telefone para finalizar seu cadastro.",
                    "error",
                )
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

            approval_status = "Ativo"
            cpf = None
            cnpj = None
            documento = None
            documento_empresa = None

        elif tipo == "profissional":
            if not has_nonempty_upload(documento):
                current_step = 3
                flash(
                    "O documento de comprovacao e obrigatorio para concluir o cadastro.",
                    "error",
                )
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

            if (
                not estado
                or not cidade
                or not telefone
                or not especialidade
                or not bio
                or not cpf
            ):
                current_step = 3
                flash(
                    "Preencha todos os dados profissionais obrigatórios.",
                    "error",
                )
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

            approval_status = "Pendente"
            empresa_nome = None
            cnpj = None
            documento_empresa = None

        else:
            if not has_nonempty_upload(documento_empresa):
                current_step = 3
                flash(
                    "O documento de comprovacao da empresa e obrigatorio para concluir o cadastro.",
                    "error",
                )
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

            if (
                not empresa_nome
                or not estado
                or not cidade
                or not telefone
                or not cnpj
            ):
                current_step = 3
                flash(
                    "Preencha todos os dados da empresa obrigatórios.",
                    "error",
                )
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

            approval_status = "Pendente"
            cpf = None
            documento = None

        if not _is_valid_phone(telefone):
            current_step = 3
            flash("Informe um telefone com DDD e 10 ou 11 dígitos.", "error")
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if tipo == "profissional":
            cpf = _normalize_document(
                cpf,
                11,
                r"[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}",
            )

            if cpf is None:
                current_step = 3
                flash("Informe um CPF com 11 dígitos.", "error")
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

        if tipo == "empresa":
            cnpj = _normalize_document(
                cnpj,
                14,
                r"[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}",
            )

            if cnpj is None:
                current_step = 3
                flash("Informe um CNPJ com 14 dígitos.", "error")
                return _registration_error_redirect(
                    form_data, tipo, current_step
                )

        if documento and documento.filename and not allowed_file(
            documento.filename
        ):
            current_step = 3
            flash(
                "Envie o documento em PDF, JPG ou PNG.",
                "error",
            )
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if (
            documento_empresa
            and documento_empresa.filename
            and not allowed_file(documento_empresa.filename)
        ):
            current_step = 3
            flash(
                "Envie o documento da empresa em PDF, JPG ou PNG.",
                "error",
            )
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if (
            foto_perfil_file
            and foto_perfil_file.filename
            and not allowed_image_file(foto_perfil_file.filename)
        ):
            current_step = 3
            flash(
                "Envie a foto de perfil em JPG ou PNG.",
                "error",
            )
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        if (
            logo_empresa_file
            and logo_empresa_file.filename
            and not allowed_image_file(logo_empresa_file.filename)
        ):
            current_step = 3
            flash(
                "Envie o logo da empresa em JPG ou PNG.",
                "error",
            )
            return _registration_error_redirect(
                form_data, tipo, current_step
            )

        documento_upload = save_uploaded_file(documento, private=True)
        documento_empresa_upload = save_uploaded_file(
            documento_empresa, private=True
        )
        documento_filename = documento_upload[0] if documento_upload else None
        documento_empresa_filename = (
            documento_empresa_upload[0] if documento_empresa_upload else None
        )

        if documento and documento.filename and not documento_upload:
            flash("O conteúdo do documento não corresponde ao formato informado.", "error")
            return _registration_error_redirect(form_data, tipo, 3)
        if documento_empresa and documento_empresa.filename and not documento_empresa_upload:
            flash("O conteúdo do documento da empresa não corresponde ao formato informado.", "error")
            return _registration_error_redirect(form_data, tipo, 3)

        foto_perfil = save_uploaded_file(
            foto_perfil_file,
            allowed_image_file,
        )

        logo_empresa = save_uploaded_file(
            logo_empresa_file,
            allowed_image_file,
        )

        if foto_perfil_file and foto_perfil_file.filename and not foto_perfil:
            flash("O conteúdo da foto não corresponde a PNG ou JPEG.", "error")
            return _registration_error_redirect(form_data, tipo, 3)
        if logo_empresa_file and logo_empresa_file.filename and not logo_empresa:
            flash("O conteúdo do logo não corresponde a PNG ou JPEG.", "error")
            return _registration_error_redirect(form_data, tipo, 3)

        senha_segura = generate_password_hash(senha)

        db.execute(
            "INSERT INTO usuarios "
            "(nome, email, senha, telefone, cidade, tipo, bio, "
            "especialidade, empresa_nome, estado, bairro, cpf, documento, "
            "foto_perfil, cnpj, documento_empresa, logo_empresa, "
            "approval_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                nome,
                email,
                senha_segura,
                telefone,
                cidade,
                tipo,
                bio,
                especialidade,
                empresa_nome,
                estado,
                bairro,
                cpf,
                documento_filename,
                foto_perfil,
                cnpj,
                documento_empresa_filename,
                logo_empresa,
                approval_status,
            ),
        )

        user_id = db.execute(
            "SELECT id FROM usuarios WHERE email = ?", (email,)
        ).fetchone()["id"]
        for document_type, upload in (
            ("profissional", documento_upload),
            ("empresa", documento_empresa_upload),
        ):
            if upload:
                filename, mimetype, content = upload
                db.execute(
                    "INSERT INTO documentos_privados "
                    "(usuario_id, tipo, nome_arquivo, mimetype, conteudo) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user_id, document_type, filename, mimetype, content),
                )

        db.commit()

        if tipo == "cliente":
            user_id = db.execute(
                "SELECT id FROM usuarios WHERE email = ?",
                (email,),
            ).fetchone()["id"]

            session.clear()
            session["user_id"] = user_id
            session["user_name"] = nome
            session["user_type"] = tipo
            session["approval_status"] = approval_status
            session["auth_version"] = 0

            online_users.add(user_id)

            db.execute(
                "UPDATE usuarios SET status_online = ?, "
                "ultimo_acesso = datetime('now') WHERE id = ?",
                ("online", user_id),
            )

            db.commit()

            flash(
                "Cadastro concluído com sucesso! Bem-vindo ao Zenvix Connect.",
                "success",
            )
            return redirect(url_for("dashboard"))

        flash(
            "Seu cadastro foi enviado com sucesso. "
            "Aguarde aprovação para acessar o dashboard.",
            "success",
        )
        return redirect(url_for("auth.login"))

    form_data = session.pop("cadastro_form_data", {})
    tipo = session.pop("cadastro_tipo", "cliente")
    current_step = session.pop("cadastro_current_step", 1)

    db = get_db()

    categorias = db.execute(
        "SELECT nome FROM categorias ORDER BY nome"
    ).fetchall()

    brazilian_locations = get_brazilian_location_data()

    return render_template(
        "auth/cadastro.html",
        form_data=form_data,
        tipo=tipo,
        current_step=current_step,
        categorias=[row["nome"] for row in categorias],
        brazilian_locations=brazilian_locations,
        initial_city=INITIAL_REGISTRATION_CITY,
    )


@auth_bp.route("/login", methods=["GET", "POST"], endpoint="login")
def login():
    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return redirect(url_for("auth.login"))

        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")

        if not email or not senha:
            flash(
                "Informe e-mail e senha para acessar.",
                "error",
            )
            return redirect(url_for("auth.login"))

        db = get_db()
        if len(email) > 254:
            flash("E-mail ou senha invalidos.", "error")
            return redirect(url_for("auth.login"))

        rate_keys, attempt_counts = _record_login_attempt(
            db, email, request.remote_addr or "unknown"
        )
        if (
            attempt_counts[0] > LOGIN_ACCOUNT_LIMIT
            or attempt_counts[1] > LOGIN_PAIR_LIMIT
        ):
            flash("Muitas tentativas. Tente novamente em alguns minutos.", "error")
            return render_template("auth/login.html"), 429


        user = db.execute(
            "SELECT * FROM usuarios WHERE email = ?",
            (email,),
        ).fetchone()

        if not user or not user["senha"] or not check_password_hash(user["senha"], senha):
            flash(
                "E-mail ou senha inválidos.",
                "error",
            )
            return redirect(url_for("auth.login"))

        if user["approval_status"] != "Ativo":
            flash("Conta pendente, recusada ou removida nÃ£o pode iniciar sessÃ£o.", "error")
            return redirect(url_for("auth.login"))

        db.execute(
            "DELETE FROM login_rate_limits WHERE key_hash IN (?, ?)", rate_keys
        )
        session.clear()
        session["user_id"] = user["id"]
        session["user_name"] = user["nome"]
        session["user_type"] = user["tipo"]
        session["approval_status"] = user["approval_status"] or "Ativo"
        session["auth_version"] = int(user["auth_version"] or 0)

        online_users.add(user["id"])

        db.execute(
            "UPDATE usuarios SET status_online = ?, "
            "ultimo_acesso = datetime('now') WHERE id = ?",
            ("online", user["id"]),
        )

        db.commit()

        flash(
            f'Bem-vindo(a), {user["nome"]}!',
            "success",
        )

        if user["tipo"] == "admin":
            return redirect(url_for("admin_panel"))

        if user["tipo"] == "cliente":
            return redirect(url_for("dashboard_cliente"))

        if user["tipo"] == "profissional":
            return redirect(url_for("dashboard_profissional"))

        if user["tipo"] == "empresa":
            return redirect(url_for("dashboard_empresa"))

        return redirect(url_for("public.home"))

    return render_template("auth/login.html")
