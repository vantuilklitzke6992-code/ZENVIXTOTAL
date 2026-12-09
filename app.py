from flask import (
    g,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    jsonify,
    abort,
    send_file,
    send_from_directory,
)
from flask_socketio import join_room
from werkzeug.security import generate_password_hash, check_password_hash
from io import BytesIO
import sqlite3
import os
import threading
import time
import uuid

from utils.app_init import (
    app,
    socketio,
    open_browser,
    DEBUG,
    DEVELOPMENT,
    PORT,
    ADMIN_USER_TYPE,
    UPLOAD_FOLDER,
    PRIVATE_UPLOAD_FOLDER,
)
from utils.db import (
    begin_serialized_write,
    get_db,
    close_db,
    integrity_error_types,
)
from utils.security import generate_csrf_token, validate_csrf_token
from utils.presence import (
    online_users,
    register_socket,
    socket_lifecycle_lock,
    socket_connection_count,
    socket_sids_for_user,
    unregister_socket,
)
from services.provider_service import (
    enrich_provider,
    get_availability_for_user,
    get_online_providers,
    get_provider_rating,
    get_provider_recommendation_score,
    get_providers,
    get_service_by_id,
)
from utils.home_performance import (
    create_home_performance_metrics,
    get_home_performance_metrics,
    record_home_query,
)

app.config["HOME_PERF_LOG_ENABLED"] = (
    os.getenv("ZENVIX_HOME_PERF_LOG", "").strip() == "1"
)


def query_user_by_email(email):
    db = get_db()
    return db.execute("SELECT * FROM usuarios WHERE email = ?", (email,)).fetchone()


def get_user_by_id(user_id):
    db = get_db()
    metrics = get_home_performance_metrics()
    started = time.perf_counter() if metrics is not None else None
    user = db.execute(
        "SELECT * FROM usuarios WHERE id = ?", (user_id,)
    ).fetchone()
    if metrics is not None and started is not None:
        record_home_query(
            metrics,
            "auth_sql_ms",
            (time.perf_counter() - started) * 1000,
        )
    return user


def get_authenticated_socket_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = get_user_by_id(user_id)
    if not user or user["approval_status"] != "Ativo":
        return None
    if int(user["auth_version"] or 0) != int(session.get("auth_version", -1)):
        return None
    return user


@app.context_processor
def inject_header_user():
    """Provides the signed-in user's existing avatar fields to the shared header."""
    return {"header_user": getattr(g, "header_user", None)}


def is_provider_active(user):
    return bool(
        user
        and user["tipo"] in ("profissional", "empresa")
        and user["approval_status"] == "Ativo"
    )


def get_pending_users():
    db = get_db()
    return db.execute(
        "SELECT * FROM usuarios WHERE tipo IN ('profissional', 'empresa') AND approval_status = 'Pendente' ORDER BY tipo, nome"
    ).fetchall()


def get_deletion_requests():
    db = get_db()
    return db.execute(
        "SELECT * FROM usuarios WHERE deletion_requested = 1 ORDER BY nome"
    ).fetchall()


def user_can_access_service_chat(user_id, service_id, user_type=None):
    service = get_service_by_id(service_id)

    if not service:
        return False

    return user_id in {
        service["cliente_id"],
        service["profissional_id"],
    }


def get_value_proposal_for_service(service_id):
    db = get_db()
    return db.execute(
        """
        SELECT *
        FROM servico_propostas_valor
        WHERE servico_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (service_id,),
    ).fetchone()


def get_value_proposal_by_id(proposal_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM servico_propostas_valor WHERE id = ?",
        (proposal_id,),
    ).fetchone()


def _service_value(service, key, default=None):
    if isinstance(service, dict):
        return service.get(key, default)
    return service[key] if key in service.keys() else default


def normalize_service_status(service):
    """Return a recognized status; unknown persisted values stay invalid."""
    status = (_service_value(service, "status") or "Pendente").strip()
    known = {
        "Pendente", "Negociando", "Aceito", "Em andamento",
        "Aguardando confirmação", "Concluído", "Recusado", "Cancelado",
    }
    return status if status in known else None


def get_service_state(service):
    return normalize_service_status(service)


def calculate_service_effective_status(service):
    status = normalize_service_status(service)
    if status is None or status in {"Cancelado", "Concluído", "Recusado"}:
        return status
    client_confirmed = bool(_service_value(service, "cliente_confirmou_conclusao"))
    provider_confirmed = bool(_service_value(service, "profissional_confirmou_conclusao"))
    if client_confirmed and provider_confirmed:
        return "Concluído"
    if client_confirmed or provider_confirmed:
        return "Aguardando confirmação"
    return status


SERVICE_TRANSITIONS = {
    "Pendente": {"Pendente", "Aceito", "Recusado", "Cancelado"},
    "Negociando": {"Negociando", "Aceito", "Recusado", "Cancelado"},
    "Aceito": {"Aceito", "Em andamento", "Cancelado"},
    "Em andamento": {"Em andamento", "Aguardando confirmação", "Cancelado"},
    "Aguardando confirmação": {"Aguardando confirmação", "Concluído", "Cancelado"},
    "Concluído": {"Concluído"},
    "Recusado": {"Recusado"},
    "Cancelado": {"Cancelado"},
}

ACTIVE_SERVICE_STATUSES = (
    "Pendente", "Aceito", "Em andamento", "Aguardando confirmação", "Negociando",
)


def get_active_service_for_pair(db, client_id, provider_id):
    placeholders = ", ".join("?" for _ in ACTIVE_SERVICE_STATUSES)
    return db.execute(
        "SELECT id FROM servicos WHERE cliente_id = ? AND profissional_id = ? "
        f"AND status IN ({placeholders}) ORDER BY id DESC LIMIT 1",
        (client_id, provider_id, *ACTIVE_SERVICE_STATUSES),
    ).fetchone()


def service_is_transition_allowed(current_status, new_status):
    current = normalize_service_status({"status": current_status})
    return current is not None and new_status in SERVICE_TRANSITIONS.get(current, set())


def service_can_be_cancelled(service):
    status = calculate_service_effective_status(service)
    return status in {
        "Pendente", "Negociando", "Aceito", "Em andamento",
        "Aguardando confirmação",
    }


def validate_service_value(value):
    from decimal import Decimal, InvalidOperation

    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    try:
        numeric_value = Decimal(str(value).strip())
    except (TypeError, ValueError, InvalidOperation):
        return None, "Valor invalido."
    if not numeric_value.is_finite():
        return None, "Informe um valor finito."
    if numeric_value < 0:
        return None, "Valor negativo nao permitido."
    if numeric_value > Decimal("999999999.99"):
        return None, "O valor excede o limite permitido."
    try:
        rounded_value = numeric_value.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, "Valor invalido."
    return float(rounded_value), None

def get_favorite_providers(client_id):
    db = get_db()
    rows = db.execute(
        """
        SELECT u.*, AVG(a.nota) AS rating, COUNT(a.id) AS rating_count
        FROM favoritos f
        JOIN usuarios u ON f.profissional_id = u.id
        LEFT JOIN avaliacoes a ON u.id = a.profissional_id
        WHERE f.cliente_id = ?
        GROUP BY u.id
        """,
        (client_id,),
    ).fetchall()
    return rows


def get_user_review_count(user_id):
    db = get_db()
    row = db.execute(
        "SELECT COUNT(*) AS total FROM avaliacoes WHERE cliente_id = ?", (user_id,)
    ).fetchone()
    return row["total"] if row else 0


def get_messages_for_service(service_id):
    db = get_db()
    return db.execute(
        """
        SELECT m.*, u.nome AS sender_name, u.telefone AS sender_phone
        FROM mensagens m
        JOIN usuarios u ON m.remetente_id = u.id
        WHERE m.servico_id = ?
        ORDER BY m.id ASC
        """,
        (service_id,),
    ).fetchall()


def get_company_services(company_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM servicos_empresa WHERE empresa_id = ? ORDER BY id DESC",
        (company_id,),
    ).fetchall()


def get_categories():
    db = get_db()
    return db.execute("SELECT * FROM categorias ORDER BY nome").fetchall()


def get_all_users(search=None):
    db = get_db()
    query = "SELECT * FROM usuarios WHERE coalesce(approval_status, '') != 'Removado'"
    params = []
    if search:
        like_value = f"%{search}%"
        query += " AND (nome LIKE ? OR email LIKE ? OR telefone LIKE ? OR tipo LIKE ?)"
        params = [like_value] * 4
    query += " ORDER BY tipo, nome"
    return db.execute(query, tuple(params)).fetchall()


def get_system_metrics():
    db = get_db()
    total_users = db.execute("SELECT COUNT(*) AS total FROM usuarios").fetchone()[
        "total"
    ]
    active_providers = db.execute(
        "SELECT COUNT(*) AS total FROM usuarios WHERE tipo IN ('profissional', 'empresa') AND approval_status = 'Ativo'"
    ).fetchone()["total"]
    company_count = db.execute(
        "SELECT COUNT(*) AS total FROM usuarios WHERE tipo = 'empresa'"
    ).fetchone()["total"]
    completed_services = db.execute(
        "SELECT COUNT(*) AS total FROM servicos WHERE status = 'Concluído'"
    ).fetchone()["total"]
    return {
        "total_users": total_users,
        "active_providers": active_providers,
        "company_count": company_count,
        "completed_services": completed_services,
    }


def get_services_for_user(user_id, user_type):
    db = get_db()
    if user_type == "cliente":
        return db.execute(
            """
            SELECT s.*, u.nome AS profissional_nome, u.tipo AS profissional_tipo
            FROM servicos s
            LEFT JOIN usuarios u ON s.profissional_id = u.id
            WHERE s.cliente_id = ?
            ORDER BY s.id DESC
            """,
            (user_id,),
        ).fetchall()

    return db.execute(
        """
        SELECT s.*,
               cliente.nome AS cliente_nome,
               cliente.tipo AS cliente_tipo,
               cliente.cidade AS cliente_cidade,
               profissional.nome AS profissional_nome,
               profissional.tipo AS profissional_tipo
        FROM servicos s
        LEFT JOIN usuarios cliente ON s.cliente_id = cliente.id
        LEFT JOIN usuarios profissional ON s.profissional_id = profissional.id
        WHERE s.profissional_id = ? OR s.cliente_id = ?
        ORDER BY s.id DESC
        """,
        (user_id, user_id),
    ).fetchall()


def get_chat_conversations_for_user(user_id):
    db = get_db()
    rows = db.execute(
        """
        SELECT s.id AS service_id,
               CASE
                   WHEN s.cliente_id = ? THEN profissional.nome
                   ELSE cliente.nome
               END AS participant_name,
               CASE
                   WHEN s.cliente_id = ? THEN profissional.telefone
                   ELSE cliente.telefone
               END AS participant_phone,
               COALESCE(s.categoria, s.descricao, 'Solicitação') AS service_label,
               COUNT(m.id) AS message_count,
               MAX(m.criado_em) AS last_message_time
        FROM servicos s
        LEFT JOIN usuarios cliente ON s.cliente_id = cliente.id
        LEFT JOIN usuarios profissional ON s.profissional_id = profissional.id
        LEFT JOIN mensagens m ON m.servico_id = s.id
        WHERE s.cliente_id = ? OR s.profissional_id = ?
        GROUP BY s.id
        ORDER BY last_message_time DESC
        """,
        (user_id, user_id, user_id, user_id),
    ).fetchall()

    conversations = []
    for row in rows:
        last_message = db.execute(
            "SELECT mensagem FROM mensagens WHERE servico_id = ? ORDER BY id DESC LIMIT 1",
            (row["service_id"],),
        ).fetchone()
        conversations.append(
            {
                "service_id": row["service_id"],
                "participant_name": row["participant_name"] or "Participante",
                "participant_phone": row["participant_phone"],
                "service_label": row["service_label"] or "Solicitação",
                "last_message": (
                    last_message["mensagem"] if last_message else "Sem mensagens"
                ),
                "last_message_time": row["last_message_time"] or "—",
                "message_count": row["message_count"] or 0,
            }
        )

    return conversations


def get_all_chat_conversations():
    db = get_db()
    rows = db.execute("""
        SELECT s.id AS service_id,
               cliente.nome AS cliente_name,
               cliente.telefone AS cliente_phone,
               profissional.nome AS profissional_name,
               profissional.telefone AS profissional_phone,
               COALESCE(s.categoria, s.descricao, 'Solicitação') AS service_label,
               COUNT(m.id) AS message_count,
               MAX(m.criado_em) AS last_message_time
        FROM servicos s
        LEFT JOIN usuarios cliente ON s.cliente_id = cliente.id
        LEFT JOIN usuarios profissional ON s.profissional_id = profissional.id
        LEFT JOIN mensagens m ON m.servico_id = s.id
        GROUP BY s.id
        ORDER BY last_message_time DESC
        """).fetchall()

    conversations = []
    for row in rows:
        last_message = db.execute(
            "SELECT mensagem FROM mensagens WHERE servico_id = ? ORDER BY id DESC LIMIT 1",
            (row["service_id"],),
        ).fetchone()
        conversations.append(
            {
                "service_id": row["service_id"],
                "participant_name": f"{row['cliente_name'] or 'Cliente'} / {row['profissional_name'] or 'Profissional'}",
                "participant_phone": f"{row['cliente_phone'] or '—'} / {row['profissional_phone'] or '—'}",
                "service_label": row["service_label"] or "Solicitação",
                "last_message": (
                    last_message["mensagem"] if last_message else "Sem mensagens"
                ),
                "last_message_time": row["last_message_time"] or "—",
                "message_count": row["message_count"] or 0,
            }
        )

    return conversations


def get_conversation_for_participants(user_id, other_user_id):
    db = get_db()
    rows = db.execute(
        """
        SELECT cp.conversa_id
        FROM conversa_participantes cp
        WHERE cp.usuario_id IN (?, ?)
        GROUP BY cp.conversa_id
        HAVING COUNT(DISTINCT cp.usuario_id) = 2
        """,
        (user_id, other_user_id),
    ).fetchall()

    for row in rows:
        participants = [
            participant["usuario_id"]
            for participant in db.execute(
                "SELECT usuario_id FROM conversa_participantes WHERE conversa_id = ?",
                (row["conversa_id"],),
            ).fetchall()
        ]
        if {user_id, other_user_id}.issubset(set(participants)):
            return row["conversa_id"]
    return None


def get_conversation_participants(conversation_id):
    db = get_db()
    return [
        row["usuario_id"]
        for row in db.execute(
            "SELECT usuario_id FROM conversa_participantes WHERE conversa_id = ? ORDER BY id",
            (conversation_id,),
        ).fetchall()
    ]


def get_user_chat_conversations(user_id, search=None, filter_mode="all"):
    db = get_db()
    rows = db.execute(
        "SELECT conversa_id FROM conversa_participantes WHERE usuario_id = ? ORDER BY conversa_id DESC",
        (user_id,),
    ).fetchall()

    search_term = (search or "").strip().lower()
    conversations = []

    for row in rows:
        conversation_id = row["conversa_id"]
        participants = get_conversation_participants(conversation_id)
        if len(participants) < 2:
            continue

        other_user_id = next(
            (participant for participant in participants if participant != user_id),
            None,
        )
        if not other_user_id:
            continue

        partner = get_user_by_id(other_user_id)
        if not partner:
            continue

        partner_name = (partner["nome"] or "") + " " + (partner["empresa_nome"] or "")
        if search_term and search_term not in partner_name.lower():
            continue

        last_message = db.execute(
            "SELECT * FROM conversa_mensagens WHERE conversa_id = ? ORDER BY id DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()
        unread_count = get_unread_conversation_count(conversation_id, user_id)
        if filter_mode == "unread" and unread_count == 0:
            continue
        conversations.append(
            {
                "conversation_id": conversation_id,
                "partner_id": partner["id"],
                "partner_name": partner["empresa_nome"] or partner["nome"] or "Usuário",
                "partner_photo": partner["foto_perfil"] or partner["logo_empresa"],
                "partner_type": partner["tipo"],
                "partner_status": partner["status_online"] or "offline",
                "last_message": (
                    last_message["mensagem"]
                    if last_message
                    else "Nenhuma mensagem ainda"
                ),
                "last_message_time": (
                    last_message["criado_em"] if last_message else None
                ),
                "unread_count": unread_count,
            }
        )

    conversations.sort(key=lambda item: item["last_message_time"] or "", reverse=True)
    return conversations


def normalize_phone(phone):
    # Keep only digits
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())

    # If number includes country code +55, strip it when resulting length is longer than local format
    if digits.startswith("55") and len(digits) > 11:
        digits = digits[2:]

    return digits


def get_user_by_phone(phone):
    normalized = normalize_phone(phone)
    if not normalized:
        return None

    db = get_db()
    rows = db.execute(
        "SELECT * FROM usuarios WHERE telefone IS NOT NULL AND telefone != ''"
    ).fetchall()
    for row in rows:
        database_phone = normalize_phone(row["telefone"])
        if database_phone == normalized:
            approval_status = (row["approval_status"] or "").strip().lower()
            if approval_status in {"aprovado", "ativo"}:
                return row
            return None
    return None


def get_chat_contacts(user_id, search=None):
    db = get_db()
    search_term = (search or "").strip().lower()
    digits_search = normalize_phone(search)
    query = "SELECT * FROM usuarios WHERE id != ? AND lower(coalesce(approval_status, '')) IN ('aprovado','ativo')"
    params = [user_id]

    rows = db.execute(query, tuple(params)).fetchall()
    contacts = []
    for row in rows:
        row_name = (row["nome"] or "").lower()
        row_company = (row["empresa_nome"] or "").lower()
        row_phone_digits = normalize_phone(row["telefone"] or "")

        if search_term:
            if (
                search_term not in row_name
                and search_term not in row_company
                and (not digits_search or digits_search not in row_phone_digits)
            ):
                continue

        contacts.append(
            {
                "id": row["id"],
                "nome": row["nome"],
                "empresa_nome": row["empresa_nome"],
                "foto_perfil": row["foto_perfil"],
                "logo_empresa": row["logo_empresa"],
                "tipo": row["tipo"],
                "status_online": row["status_online"] or "offline",
            }
        )
    return contacts


def get_conversation_messages(conversation_id):
    db = get_db()
    return db.execute(
        """
        SELECT cm.*, u.nome AS sender_name, u.tipo AS sender_type
        FROM conversa_mensagens cm
        LEFT JOIN usuarios u ON cm.remetente_id = u.id
        WHERE cm.conversa_id = ?
        ORDER BY cm.id ASC
        """,
        (conversation_id,),
    ).fetchall()


def get_unread_conversation_count(conversation_id, user_id):
    db = get_db()
    row = db.execute(
        "SELECT COUNT(*) AS total FROM conversa_mensagens WHERE conversa_id = ? AND remetente_id != ? AND lida = 0",
        (conversation_id, user_id),
    ).fetchone()
    return row["total"] if row else 0


@app.route("/conversar/<int:partner_id>", methods=["POST"])
def iniciar_conversa(partner_id):
    if "user_id" not in session:
        flash("Faça login para conversar com este usuário.", "error")
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    if partner_id == user_id:
        flash("Você não pode iniciar uma conversa consigo mesmo.", "error")
        return redirect(url_for("dashboard"))

    partner = get_user_by_id(partner_id)
    if not partner:
        flash("Usuário não encontrado.", "error")
        return redirect(url_for("profissionais"))

    begin_serialized_write("conversas")
    conversation_id = get_conversation_for_participants(user_id, partner_id)
    if conversation_id is None:
        db = get_db()
        cursor = db.execute(
            "INSERT INTO conversas (criado_em) VALUES (datetime('now')) RETURNING id"
        )
        conversation_id = cursor.fetchone()["id"]
        db.execute(
            "INSERT INTO conversa_participantes (conversa_id, usuario_id) VALUES (?, ?)",
            (conversation_id, user_id),
        )
        db.execute(
            "INSERT INTO conversa_participantes (conversa_id, usuario_id) VALUES (?, ?)",
            (conversation_id, partner_id),
        )
        db.commit()
        flash(
            "Conversa iniciada. Você pode trocar mensagens antes da contratação.",
            "success",
        )

    return redirect(url_for("visualizar_conversa", conversation_id=conversation_id))


@app.route("/conversa/<int:conversation_id>", methods=["GET", "POST"])
def visualizar_conversa(conversation_id):
    if "user_id" not in session:
        flash("Faça login para acessar a conversa.", "error")
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    db = get_db()
    participant = db.execute(
        "SELECT 1 FROM conversa_participantes WHERE conversa_id = ? AND usuario_id = ?",
        (conversation_id, user_id),
    ).fetchone()
    if not participant:
        flash("Você não tem acesso a esta conversa.", "error")
        return redirect(url_for("dashboard"))

    conversation = db.execute(
        "SELECT * FROM conversas WHERE id = ?", (conversation_id,)
    ).fetchone()
    if not conversation:
        flash("Conversa não encontrada.", "error")
        return redirect(url_for("dashboard"))

    participants = [
        row["usuario_id"]
        for row in db.execute(
            "SELECT usuario_id FROM conversa_participantes WHERE conversa_id = ? ORDER BY id",
            (conversation_id,),
        ).fetchall()
    ]
    other_user_id = next((item for item in participants if item != user_id), None)
    partner = get_user_by_id(other_user_id) if other_user_id else None
    partner_is_provider = bool(
        partner and partner["tipo"] in {"profissional", "empresa"}
    )

    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return redirect(
                url_for("visualizar_conversa", conversation_id=conversation_id)
            )

        mensagem = request.form.get("mensagem", "").strip()
        if not mensagem:
            flash("Escreva uma mensagem para enviar.", "error")
            return redirect(
                url_for("visualizar_conversa", conversation_id=conversation_id)
            )

        db.execute(
            "INSERT INTO conversa_mensagens (conversa_id, remetente_id, mensagem, criado_em, lida) VALUES (?, ?, ?, datetime('now'), 0)",
            (conversation_id, user_id, mensagem),
        )
        db.commit()

        sender = get_user_by_id(user_id)
        recipient_id = next(
            (participant for participant in participants if participant != user_id),
            None,
        )
        payload = {
            "conversation_id": conversation_id,
            "remetente_id": user_id,
            "usuario": sender["nome"] if sender else "Usuário",
            "mensagem": mensagem,
            "criado_em": "Agora",
        }
        socketio.emit(
            "nova_mensagem_conversa", payload, to=f"conversation_{conversation_id}"
        )
        if recipient_id:
            socketio.emit("nova_notificacao", payload, to=f"user_{recipient_id}")
            socketio.emit("mensagem_recebida", payload, to=f"user_{recipient_id}")

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"success": True, "payload": payload})

        return redirect(url_for("visualizar_conversa", conversation_id=conversation_id))

    unread_count = get_unread_conversation_count(conversation_id, user_id)
    messages = get_conversation_messages(conversation_id)

    other_user_id = next(
        (participant for participant in participants if participant != user_id), None
    )
    if other_user_id:
        socketio.emit(
            "mensagem_lida",
            {"conversation_id": conversation_id, "user_id": user_id},
            to=f"user_{other_user_id}",
        )

    return render_template(
        "conversa.html",
        conversation=conversation,
        partner=partner,
        partner_is_provider=partner_is_provider,
        messages=messages,
        unread_count=unread_count,
    )


@app.route("/chat", strict_slashes=False)
@app.route("/chat/", strict_slashes=False)
def chat_index():
    if "user_id" not in session:
        flash("Faça login para acessar o chat.", "error")
        return redirect(url_for("auth.login"))

    user = get_user_by_id(session["user_id"])
    if not user:
        flash("Usuário não encontrado.", "error")
        return redirect(url_for("auth.login"))

    search = request.args.get("q", "").strip()
    phone = request.args.get("phone", "").strip()
    filter_mode = request.args.get("filter", "all")
    conversations = get_user_chat_conversations(
        session["user_id"], search=search, filter_mode=filter_mode
    )
    contacts = get_chat_contacts(session["user_id"], search=search)

    phone_contact = None
    if phone:
        found_user = get_user_by_phone(phone)
        if found_user:
            if found_user["id"] == user["id"]:
                flash("Este é o seu número cadastrado.", "info")
            else:
                phone_contact = {
                    "id": found_user["id"],
                    "nome": found_user["nome"],
                    "empresa_nome": found_user["empresa_nome"],
                    "foto_perfil": found_user["foto_perfil"],
                    "logo_empresa": found_user["logo_empresa"],
                    "tipo": found_user["tipo"],
                    "status_online": found_user["status_online"] or "offline",
                    "telefone": found_user["telefone"],
                }

    if not search and not phone:
        existing_partner_ids = {
            conversation["partner_id"] for conversation in conversations
        }
        contacts = [
            contact for contact in contacts if contact["id"] not in existing_partner_ids
        ]

    return render_template(
        "chat/index.html",
        user=user,
        conversations=conversations,
        contacts=contacts,
        search=search,
        phone=phone,
        phone_contact=phone_contact,
    )


def user_has_reviewed_service(service_id):
    db = get_db()
    row = db.execute(
        "SELECT id FROM avaliacoes WHERE servico_id = ?", (service_id,)
    ).fetchone()
    return row is not None


@app.before_request
def before_request():
    g.header_user = None
    if (
        request.endpoint == "public.home"
        and app.config["HOME_PERF_LOG_ENABLED"]
    ):
        g.home_perf = create_home_performance_metrics(time.perf_counter())
    if request.method not in {"GET", "HEAD", "OPTIONS", "TRACE"}:
        if not validate_csrf_token():
            abort(400, description="CSRF token ausente ou invÃ¡lido.")
    if request.endpoint == "static":
        static_filename = request.view_args.get("filename", "")
        if os.path.basename(static_filename).startswith(".deletion-"):
            abort(404)
        if static_filename.startswith("uploads/"):
            upload_name = os.path.basename(static_filename)
            is_private_document = get_db().execute(
                "SELECT 1 FROM usuarios WHERE documento = ? "
                "OR documento_empresa = ? LIMIT 1",
                (upload_name, upload_name),
            ).fetchone()
            if is_private_document:
                abort(404)
        return

    user_id = session.get("user_id")
    if not user_id:
        return

    user = get_user_by_id(user_id)
    if not user:
        session.clear()
        return
    approval = user["approval_status"]
    if approval != "Ativo" or int(user["auth_version"] or 0) != int(session.get("auth_version", -1)):
        session.clear()
        if request.endpoint not in {"auth.login", "auth.cadastro", "public.home", "static"}:
            flash("Sua conta ou sessÃ£o nÃ£o estÃ¡ mais ativa. Entre novamente.", "error")
            return redirect(url_for("auth.login"))
        return
    g.header_user = user
    metrics = get_home_performance_metrics()
    if metrics is not None:
        metrics["authenticated"] = True
    online_users.add(user["id"])
    session["approval_status"] = approval
    session["user_name"] = user["nome"]
    session["user_type"] = user["tipo"]


@app.errorhandler(413)
def upload_too_large(_error):
    flash("O arquivo enviado excede o limite de 16 MB.", "error")
    return redirect(url_for("auth.cadastro"))


@app.teardown_appcontext
def teardown_appcontext(exception):
    close_db(exception)


@app.get("/service-worker.js")
def service_worker():
    response = send_from_directory(
        app.static_folder,
        "service-worker.js",
        mimetype="application/javascript",
        max_age=0,
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/healthz")
def healthcheck():
    """Readiness probe for the web process and configured database connection."""
    try:
        get_db().execute("SELECT 1").fetchone()
    except Exception:
        app.logger.exception("Health check dependency failed")
        return {"status": "unhealthy"}, 503
    return {"status": "ok"}, 200


# Public and auth routes are provided by blueprints in routes/public.py and routes/auth.py.


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Informe seu e-mail para receber as instruções.", "error")
            return render_template("forgot_password.html")

        query_user_by_email(email)
        flash(
            "Se o e-mail estiver cadastrado, enviaremos instruções de recuperação em breve.",
            "success",
        )
        return redirect(url_for("auth.login"))

    return render_template("forgot_password.html")


@app.route("/logout", methods=["POST"])
def logout():
    if session.get("user_id"):
        user_id = session["user_id"]
        if socket_connection_count(user_id) == 0:
            online_users.discard(user_id)
            db = get_db()
            db.execute(
                "UPDATE usuarios SET status_online = 'offline' WHERE id = ?", (user_id,)
            )
            db.commit()
    session.clear()
    flash("Você saiu da sessão.", "success")
    return redirect(url_for("public.home"))


@app.route("/presenca/heartbeat", methods=["POST"])
def presence_heartbeat():
    if not session.get("user_id"):
        return {"authenticated": False}, 401
    db = get_db()
    db.execute(
        "UPDATE usuarios SET status_online = 'online', ultimo_acesso = datetime('now') WHERE id = ?",
        (session["user_id"],),
    )
    db.commit()
    return {"authenticated": True, "online": True}


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        flash("Faça login para acessar seu painel.", "error")
        return redirect(url_for("auth.login"))

    user_type = session["user_type"]
    if user_type == "cliente":
        return redirect(url_for("dashboard_cliente"))
    if user_type == "profissional":
        return redirect(url_for("dashboard_profissional"))
    if user_type == "empresa":
        return redirect(url_for("dashboard_empresa"))
    if user_type == ADMIN_USER_TYPE:
        return redirect(url_for("admin_panel"))

    return redirect(url_for("public.home"))


@app.route("/admin")
def admin_panel():
    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    search = request.args.get("q", "").strip()
    pending_users = get_pending_users()
    deletion_requests = get_deletion_requests()
    metrics = get_system_metrics()
    all_users = get_all_users(search=search)
    categories = get_categories()
    return render_template(
        "admin/dashboard.html",
        pending_users=pending_users,
        deletion_requests=deletion_requests,
        metrics=metrics,
        all_users=all_users,
        categories=categories,
        search=search,
    )


@app.route("/admin/documento/<int:user_id>/<document_type>")
def admin_view_document(user_id, document_type):
    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    field = {"profissional": "documento", "empresa": "documento_empresa"}.get(
        document_type
    )
    user = get_user_by_id(user_id)
    filename = user[field] if user and field else None
    if not filename:
        flash("Nenhum documento foi enviado para este cadastro.", "info")
        return redirect(url_for("admin_panel"))

    db = get_db()
    private_document = db.execute(
        "SELECT nome_arquivo, mimetype, conteudo FROM documentos_privados "
        "WHERE usuario_id = ? AND tipo = ?",
        (user_id, document_type),
    ).fetchone()
    if private_document:
        response = send_file(
            BytesIO(private_document["conteudo"]),
            mimetype=private_document["mimetype"],
            download_name=private_document["nome_arquivo"],
            as_attachment=False,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    # TODO: Remove this fallback after confirming the production migration is complete.
    safe_name = os.path.basename(filename)
    for legacy_folder in (PRIVATE_UPLOAD_FOLDER, UPLOAD_FOLDER):
        if os.path.isfile(os.path.join(legacy_folder, safe_name)):
            response = send_from_directory(
                legacy_folder, safe_name, as_attachment=False
            )
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Cache-Control"] = "no-store"
            return response
    flash("Documento não encontrado no armazenamento.", "error")
    return redirect(url_for("admin_panel"))


@app.route("/admin/aprovar-usuario/<int:user_id>", methods=["POST"])
def admin_approve_user(user_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("admin_panel"))

    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    user = get_user_by_id(user_id)
    if not user or user["tipo"] not in ("profissional", "empresa"):
        flash("Usuário inválido.", "error")
        return redirect(url_for("admin_panel"))

    db = get_db()
    db.execute("UPDATE usuarios SET approval_status = 'Ativo', auth_version = coalesce(auth_version, 0) + 1 WHERE id = ?", (user_id,))
    db.commit()
    flash("Usuário aprovado com sucesso.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/dashboard-cliente")
def dashboard_cliente():
    if "user_id" not in session:
        flash("Faça login para acessar seu painel.", "error")
        return redirect(url_for("auth.login"))
    if session.get("user_type") != "cliente":
        flash("Acesso restrito ao painel de cliente.", "error")
        return redirect(url_for("dashboard"))

    user_id = session["user_id"]
    user = get_user_by_id(user_id)
    services = get_services_for_user(user_id, "cliente")

    pending_requests = [
        service for service in services if service["status"] == "Pendente"
    ]
    active_services = [
        service
        for service in services
        if service["status"] in ("Aceito", "Em andamento")
    ]
    history_services = [
        service for service in services if service["status"] == "Concluído"
    ]
    for service in history_services:
        service["reviewed"] = user_has_reviewed_service(service["id"])

    favorites = get_favorite_providers(user_id)
    review_count = get_user_review_count(user_id)
    online_providers = get_online_providers()
    online_professionals = [
        provider for provider in online_providers if provider["tipo"] == "profissional"
    ][:3]
    online_companies = [
        provider for provider in online_providers if provider["tipo"] == "empresa"
    ][:3]

    return render_template(
        "cliente/dashboard.html",
        user=user,
        recent_services=services[:3],
        total_services=len(services),
        in_progress_services=len(active_services),
        completed_services=len(history_services),
        review_count=review_count,
        pending_requests=pending_requests,
        active_services=active_services,
        history_services=history_services,
        favorites=favorites,
        online_professionals=online_professionals,
        online_companies=online_companies,
    )


@app.route("/dashboard-profissional")
def dashboard_profissional():
    if "user_id" not in session:
        flash("Faça login para acessar seu painel.", "error")
        return redirect(url_for("auth.login"))
    if session.get("user_type") != "profissional":
        flash("Acesso restrito ao painel de profissional.", "error")
        return redirect(url_for("dashboard"))

    user_id = session["user_id"]
    user = get_user_by_id(user_id)
    services = get_services_for_user(user_id, "profissional")
    pending_requests = [
        service for service in services if service["status"] == "Pendente"
    ]
    accepted_services = [
        service for service in services if service["status"] == "Aceito"
    ]
    in_progress_services = [
        service for service in services if service["status"] == "Em andamento"
    ]
    active_services = [
        service
        for service in services
        if service["status"] in ("Aceito", "Em andamento")
    ]
    completed_services = [
        service for service in services if service["status"] == "Concluído"
    ]
    rating, _ = get_provider_rating(user_id)
    availability = get_availability_for_user(user_id)
    earnings = sum(
        service["valor"] or 0 for service in completed_services if service["valor"]
    )
    commission = round(earnings * 0.2, 2)

    return render_template(
        "profissional/dashboard.html",
        user=user,
        approval_status=user["approval_status"] or "Ativo",
        pending_requests=pending_requests,
        accepted_services=accepted_services,
        active_services=active_services,
        in_progress_services=in_progress_services,
        completed_services=completed_services,
        rating=rating,
        availability=availability,
        earnings=round(earnings, 2),
        commission=commission,
        online_now=True,
    )


@app.route("/dashboard-empresa")
def dashboard_empresa():
    if "user_id" not in session:
        flash("Faça login para acessar seu painel.", "error")
        return redirect(url_for("auth.login"))
    if session.get("user_type") != "empresa":
        flash("Acesso restrito ao painel de empresa.", "error")
        return redirect(url_for("dashboard"))

    user_id = session["user_id"]
    user = get_user_by_id(user_id)
    services = get_services_for_user(user_id, "empresa")
    company_services = get_company_services(user_id)
    completed_services = sum(
        1 for service in services if service["status"] == "Concluído"
    )
    in_progress_services = sum(
        1 for service in services if service["status"] == "Em andamento"
    )
    total_requests = len(services)
    rating, _ = get_provider_rating(user_id)
    categories = get_categories()

    return render_template(
        "empresa/dashboard.html",
        user=user,
        approval_status=user["approval_status"] or "Ativo",
        company_services=company_services,
        company_requests=services,
        total_requests=total_requests,
        completed_services=completed_services,
        in_progress_services=in_progress_services,
        rating=rating,
        categories=categories,
        total_services=len(company_services),
        online_now=True,
    )


@app.route("/favorito/<int:provider_id>/toggle", methods=["POST"])
def toggle_favorite(provider_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("dashboard_cliente"))

    if "user_id" not in session or session.get("user_type") != "cliente":
        flash("Apenas clientes podem gerenciar favoritos.", "error")
        return redirect(url_for("dashboard_cliente"))

    client_id = session["user_id"]
    db = get_db()
    existing = db.execute(
        "SELECT id FROM favoritos WHERE cliente_id = ? AND profissional_id = ?",
        (client_id, provider_id),
    ).fetchone()
    if existing:
        db.execute("DELETE FROM favoritos WHERE id = ?", (existing["id"],))
        flash("Profissional removido dos favoritos.", "success")
    else:
        db.execute(
            "INSERT INTO favoritos (cliente_id, profissional_id) VALUES (?, ?)",
            (client_id, provider_id),
        )
        flash("Profissional adicionado aos favoritos.", "success")
    db.commit()
    return redirect(url_for("dashboard_cliente"))


@app.route("/servico/<int:service_id>/chat", methods=["GET", "POST"])
def servico_chat(service_id):
    if "user_id" not in session:
        flash("Faça login para acessar o chat.", "error")
        return redirect(url_for("auth.login"))

    service = get_service_by_id(service_id)
    if not service:
        flash("Serviço não encontrado.", "error")
        return redirect(url_for("dashboard"))

    user_id = session["user_id"]
    if not user_can_access_service_chat(
        user_id,
        service_id,
        session.get("user_type"),
    ):
        flash("Sem permissão para acessar este chat.", "error")
        return redirect(url_for("dashboard"))

    client_user = get_user_by_id(service["cliente_id"])
    professional_user = get_user_by_id(service["profissional_id"])
    client_phone = client_user["telefone"] if client_user else None
    professional_phone = professional_user["telefone"] if professional_user else None

    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return redirect(url_for("servico_chat", service_id=service_id))

        mensagem = request.form.get("mensagem", "").strip()
        if not mensagem:
            flash("Escreva uma mensagem para enviar.", "error")
            return redirect(url_for("servico_chat", service_id=service_id))

        if not user_can_access_service_chat(
            user_id,
            service_id,
            session.get("user_type"),
        ):
            flash("Sem permissão para enviar mensagens neste chat.", "error")
            return redirect(url_for("dashboard"))
        db = get_db()
        db.execute(
            "INSERT INTO mensagens (servico_id, remetente_id, mensagem, criado_em) VALUES (?, ?, ?, datetime('now'))",
            (service_id, user_id, mensagem),
        )
        db.commit()

        sender = get_user_by_id(user_id)
        payload = {
            "service_id": service_id,
            "remetente_id": user_id,
            "usuario": sender["nome"] if sender else "Usuário",
            "telefone": sender["telefone"] if sender else None,
            "mensagem": mensagem,
            "criado_em": "Agora",
        }

        socketio.emit("nova_mensagem", payload, to=f"service_{service_id}")

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"success": True, "payload": payload})

        return redirect(url_for("servico_chat", service_id=service_id))

    messages = get_messages_for_service(service_id)
    value_proposal = get_value_proposal_for_service(service_id)
    service_effective_status = calculate_service_effective_status(service)
    can_manage_value = service_effective_status not in {
        "Concluído",
        "Cancelado",
    } and user_id in {
        service["cliente_id"],
        service["profissional_id"],
    }
    can_respond_to_proposal = (
        bool(value_proposal)
        and value_proposal["estado"] == "Pendente"
        and user_id in {service["cliente_id"], service["profissional_id"]}
        and user_id != value_proposal["proponente_id"]
    )
    return render_template(
        "chat.html",
        service=service,
        service_effective_status=service_effective_status,
        messages=messages,
        client_phone=client_phone,
        professional_phone=professional_phone,
        value_proposal=value_proposal,
        can_manage_value=can_manage_value,
        can_respond_to_proposal=can_respond_to_proposal,
    )


@app.route("/admin/remover-usuario/<int:user_id>", methods=["POST"])
def admin_remove_user(user_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("admin_panel"))

    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    if user_id == session["user_id"]:
        flash("Você não pode remover seu próprio usuário.", "error")
        return redirect(url_for("admin_panel"))

    user = get_user_by_id(user_id)
    if not user:
        flash("Usuário não encontrado.", "error")
        return redirect(url_for("admin_panel"))

    if user["tipo"] == ADMIN_USER_TYPE:
        flash("Não é permitido remover outro administrador.", "error")
        return redirect(url_for("admin_panel"))

    db = get_db()
    legacy_filenames = _delete_user_documents(db, user)
    db.execute(
        "UPDATE usuarios SET approval_status = 'Removado', status_online = 'offline', auth_version = coalesce(auth_version, 0) + 1 WHERE id = ?",
        (user_id,),
    )
    db.commit()
    _delete_unreferenced_legacy_files(db, user_id, legacy_filenames)
    flash("Usuário removido com sucesso.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/disponibilidade/adicionar", methods=["POST"])
def add_availability():
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("dashboard_profissional"))

    if "user_id" not in session or session.get("user_type") != "profissional":
        flash("Apenas profissionais podem cadastrar disponibilidade.", "error")
        return redirect(url_for("dashboard_profissional"))

    if not is_provider_active(get_user_by_id(session["user_id"])):
        return redirect(url_for("dashboard_profissional"))

    dia_semana = request.form.get("dia_semana", "").strip()
    horario_inicio = request.form.get("horario_inicio", "").strip()
    horario_fim = request.form.get("horario_fim", "").strip()

    if not dia_semana or not horario_inicio or not horario_fim:
        flash("Preencha todos os campos da disponibilidade.", "error")
        return redirect(url_for("dashboard_profissional"))

    db = get_db()
    db.execute(
        "INSERT INTO disponibilidade (profissional_id, dia_semana, horario_inicio, horario_fim) VALUES (?, ?, ?, ?)",
        (session["user_id"], dia_semana, horario_inicio, horario_fim),
    )
    db.commit()
    flash("Disponibilidade adicionada com sucesso.", "success")
    return redirect(url_for("dashboard_profissional"))


@app.route("/disponibilidade/<int:availability_id>/remover", methods=["POST"])
def remove_availability(availability_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("dashboard_profissional"))

    if "user_id" not in session or session.get("user_type") != "profissional":
        flash("Apenas profissionais podem remover disponibilidade.", "error")
        return redirect(url_for("dashboard_profissional"))

    db = get_db()
    db.execute(
        "DELETE FROM disponibilidade WHERE id = ? AND profissional_id = ?",
        (availability_id, session["user_id"]),
    )
    db.commit()
    flash("Disponibilidade removida.", "success")
    return redirect(url_for("dashboard_profissional"))


@app.route("/empresa/servico/adicionar", methods=["POST"])
def add_company_service():
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("dashboard_empresa"))

    if "user_id" not in session or session.get("user_type") != "empresa":
        flash("Apenas empresas podem cadastrar serviços.", "error")
        return redirect(url_for("dashboard_empresa"))

    if not is_provider_active(get_user_by_id(session["user_id"])):
        return redirect(url_for("dashboard_empresa"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip()
    valor = request.form.get("valor", "").strip()

    if not titulo or not descricao:
        flash("Preencha título e descrição do serviço.", "error")
        return redirect(url_for("dashboard_empresa"))

    valor_real, value_error = validate_service_value(valor)
    if value_error:
        flash(value_error, "error")
        return redirect(url_for("dashboard_empresa"))

    db = get_db()
    db.execute(
        "INSERT INTO servicos_empresa (empresa_id, titulo, descricao, valor) VALUES (?, ?, ?, ?)",
        (session["user_id"], titulo, descricao, valor_real),
    )
    db.commit()
    flash("Serviço cadastrado com sucesso.", "success")
    return redirect(url_for("dashboard_empresa"))


@app.route("/empresa/servico/<int:service_id>/remover", methods=["POST"])
def remove_company_service(service_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("dashboard_empresa"))

    if "user_id" not in session or session.get("user_type") != "empresa":
        flash("Apenas empresas podem remover serviços.", "error")
        return redirect(url_for("dashboard_empresa"))

    db = get_db()
    db.execute(
        "DELETE FROM servicos_empresa WHERE id = ? AND empresa_id = ?",
        (service_id, session["user_id"]),
    )
    db.commit()
    flash("Serviço removido.", "success")
    return redirect(url_for("dashboard_empresa"))


@app.route("/admin/recusar-usuario/<int:user_id>", methods=["POST"])
def admin_reject_user(user_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("admin_panel"))

    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    motivo = request.form.get("motivo", "").strip()
    db = get_db()
    user = get_user_by_id(user_id)
    if not user:
        flash("Usuário não encontrado.", "error")
        return redirect(url_for("admin_panel"))

    legacy_filenames = _delete_user_documents(db, user)
    db.execute(
        "UPDATE usuarios SET approval_status = 'Recusado', rejection_reason = ?, auth_version = coalesce(auth_version, 0) + 1 WHERE id = ?",
        (motivo or "Requisição recusada.", user_id),
    )
    db.commit()
    _delete_unreferenced_legacy_files(db, user_id, legacy_filenames)
    flash("Usuário recusado com sucesso.", "success")
    return redirect(url_for("admin_panel"))


def _delete_user_documents(db, user):
    # Collect verification documents and public identity files for cleanup.
    legacy_filenames = {
        os.path.basename(user[field])
        for field in ("documento", "documento_empresa", "foto_perfil", "logo_empresa")
        if user[field]
    }
    private_files = db.execute(
        "SELECT nome_arquivo FROM documentos_privados WHERE usuario_id = ?",
        (user["id"],),
    ).fetchall()
    legacy_filenames.update(
        os.path.basename(row["nome_arquivo"])
        for row in private_files
        if row["nome_arquivo"]
    )
    db.execute(
        "DELETE FROM documentos_privados WHERE usuario_id = ?",
        (user["id"],),
    )
    return legacy_filenames


def _delete_unreferenced_legacy_files(db, user_id, filenames):
    for filename in filenames:
        still_referenced = db.execute(
            "SELECT 1 FROM usuarios WHERE id != ? "
            "AND (documento = ? OR documento_empresa = ? "
            "OR foto_perfil = ? OR logo_empresa = ?) LIMIT 1",
            (user_id, filename, filename, filename, filename),
        ).fetchone()
        if still_referenced:
            continue
        for folder in (PRIVATE_UPLOAD_FOLDER, UPLOAD_FOLDER):
            path = os.path.join(folder, filename)
            if os.path.isfile(path):
                os.remove(path)


def _stage_unreferenced_legacy_files(db, user_id, filenames):
    """Atomically move unshared files aside until the DB transaction commits."""
    staged = []
    try:
        for filename in filenames:
            still_referenced = db.execute(
                "SELECT 1 FROM usuarios WHERE id != ? "
                "AND (documento = ? OR documento_empresa = ? "
                "OR foto_perfil = ? OR logo_empresa = ?) LIMIT 1",
                (user_id, filename, filename, filename, filename),
            ).fetchone()
            if still_referenced:
                continue
            for folder in (PRIVATE_UPLOAD_FOLDER, UPLOAD_FOLDER):
                source = os.path.join(folder, filename)
                if not os.path.isfile(source):
                    continue
                target = os.path.join(
                    folder, f".deletion-{uuid.uuid4().hex}-{filename}"
                )
                os.replace(source, target)
                staged.append((source, target))
        return staged
    except OSError:
        _restore_staged_files(staged)
        raise


def _restore_staged_files(staged):
    for source, target in reversed(staged):
        if os.path.exists(target):
            os.replace(target, source)


def _finalize_staged_files(staged):
    for _source, target in staged:
        try:
            os.remove(target)
        except OSError:
            app.logger.exception("Falha ao limpar arquivo de exclusao anonimizado")


@app.route("/admin/processar-exclusao/<int:user_id>", methods=["POST"])
def admin_process_deletion_request(user_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("admin_panel"))

    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    user = get_user_by_id(user_id)
    if not user or not user["deletion_requested"]:
        flash("Solicitação de exclusão não encontrada.", "error")
        return redirect(url_for("admin_panel"))

    db = get_db()
    if user["tipo"] == ADMIN_USER_TYPE:
        flash("Uma conta administrativa n??o pode ser processada por este fluxo.", "error")
        return redirect(url_for("admin_panel"))

    legacy_filenames = _delete_user_documents(db, user)
    staged_files = []
    try:
        # Keep relation-bearing history; erase direct identity and revoke cookies.
        db.execute(
            "DELETE FROM oidc_transactions WHERE usuario_id = ?",
            (user_id,),
        )
        db.execute(
            "DELETE FROM external_identities WHERE usuario_id = ?",
            (user_id,),
        )
        db.execute(
            "UPDATE usuarios SET approval_status = 'Removado', status_online = 'offline', "
            "deletion_requested = 0, auth_version = coalesce(auth_version, 0) + 1, "
            "nome = ?, email = ?, senha = ?, telefone = NULL, cidade = NULL, estado = NULL, bairro = NULL, "
            "bio = NULL, especialidade = NULL, empresa_nome = NULL, cpf = NULL, cnpj = NULL, "
            "foto_perfil = NULL, logo_empresa = NULL, documento = NULL, documento_empresa = NULL "
            "WHERE id = ?",
            (
                f"Conta removida {user_id}",
                f"deleted-{user_id}@invalid.invalid",
                generate_password_hash(uuid.uuid4().hex),
                user_id,
            ),
        )
        staged_files = _stage_unreferenced_legacy_files(db, user_id, legacy_filenames)
        db.commit()
    except Exception:
        db.rollback()
        _restore_staged_files(staged_files)
        app.logger.exception("Falha ao processar exclusao; transacao revertida")
        flash("Nao foi possivel concluir a solicitacao. Tente novamente.", "error")
        return redirect(url_for("admin_panel"))
    _finalize_staged_files(staged_files)
    flash("Solicitação de exclusão processada.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/categorias", methods=["POST"])
def admin_add_category():
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("admin_panel"))

    if "user_id" not in session or session.get("user_type") != ADMIN_USER_TYPE:
        flash("Acesso restrito ao administrador.", "error")
        return redirect(url_for("auth.login"))

    nome = request.form.get("categoria_nome", "").strip()
    if not nome:
        flash("Informe o nome da categoria.", "error")
        return redirect(url_for("admin_panel"))

    db = get_db()
    try:
        db.execute("INSERT INTO categorias (nome) VALUES (?)", (nome,))
        db.commit()
        flash("Categoria adicionada com sucesso.", "success")
    except integrity_error_types():
        flash("Esta categoria já existe.", "error")
    return redirect(url_for("admin_panel"))


@app.route("/servico/<int:service_id>/recusar", methods=["POST"])
def recusar_servico(service_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("dashboard_profissional"))

    if "user_id" not in session or session.get("user_type") not in (
        "profissional",
        "empresa",
    ):
        flash("Apenas prestadores podem recusar serviços.", "error")
        return redirect(url_for("dashboard_profissional"))

    user = get_user_by_id(session["user_id"])
    if not is_provider_active(user):
        flash(
            "Seu perfil está pendente de aprovação. Recusa de serviços não está disponível.",
            "error",
        )
        return redirect(url_for("dashboard_profissional"))

    begin_serialized_write("servicos")
    service = get_service_by_id(service_id)
    if not service or service["profissional_id"] != session["user_id"]:
        flash("Serviço não encontrado ou sem permissão.", "error")
        return redirect(url_for("dashboard_profissional"))

    current_status = calculate_service_effective_status(service)
    if not service_is_transition_allowed(current_status, "Recusado"):
        flash("Este serviço não pode mais ser recusado.", "error")
        return redirect(url_for("dashboard_profissional"))

    db = get_db()
    db.execute("UPDATE servicos SET status = 'Recusado' WHERE id = ?", (service_id,))
    db.commit()
    flash("Serviço recusado.", "success")
    return redirect(url_for("dashboard_profissional"))


@app.route("/perfil", methods=["GET", "POST"])
def perfil():
    if "user_id" not in session:
        flash("Faça login para editar seu perfil.", "error")
        return redirect(url_for("auth.login"))

    user = get_user_by_id(session["user_id"])
    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return render_template("perfil.html", user=user)

        nome = request.form.get("nome", "").strip()
        if not nome:
            flash("Informe seu nome para atualizar o perfil.", "error")
            return render_template("perfil.html", user=user)

        telefone = request.form.get("telefone", "").strip()
        cidade = request.form.get("cidade", "").strip()
        bio = request.form.get("bio", "").strip()
        especialidade = request.form.get("especialidade", "").strip()
        empresa_nome = request.form.get("empresa_nome", "").strip()
        db = get_db()
        db.execute(
            """UPDATE usuarios SET nome = ?, telefone = ?, cidade = ?, bio = ?, especialidade = ?, empresa_nome = ?
            WHERE id = ?""",
            (nome, telefone, cidade, bio, especialidade, empresa_nome, user["id"]),
        )
        db.commit()
        session["user_name"] = nome
        flash("Perfil atualizado com sucesso.", "success")
        return redirect(url_for("perfil"))

    return render_template("perfil.html", user=user)


@app.route("/perfil/alterar-senha", methods=["GET", "POST"])
def alterar_senha():
    if "user_id" not in session:
        flash("Faça login para alterar a senha.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return render_template("alterar_senha.html")

        senha_atual = request.form.get("senha_atual", "")
        nova_senha = request.form.get("nova_senha", "")
        confirm_nova_senha = request.form.get("confirm_nova_senha", "")

        user = get_user_by_id(session["user_id"])
        if not check_password_hash(user["senha"], senha_atual):
            flash("Senha atual incorreta.", "error")
            return render_template("alterar_senha.html")

        if nova_senha != confirm_nova_senha or not nova_senha:
            flash("As novas senhas devem coincidir.", "error")
            return render_template("alterar_senha.html")

        db = get_db()
        user_id = session["user_id"]
        with socket_lifecycle_lock:
            db.execute(
                "UPDATE usuarios SET senha = ?, auth_version = coalesce(auth_version, 0) + 1 WHERE id = ?",
                (generate_password_hash(nova_senha), user_id),
            )
            db.commit()
            for sid in socket_sids_for_user(user_id):
                socketio.server.disconnect(sid, namespace="/")
        session.clear()
        flash("Senha atualizada com sucesso.", "success")
        return redirect(url_for("auth.login"))

    return render_template("alterar_senha.html")


@app.route("/perfil/excluir-conta", methods=["GET", "POST"])
def excluir_conta():
    if "user_id" not in session:
        flash("Faça login para solicitar exclusão.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return render_template("excluir_conta.html")

        db = get_db()
        db.execute(
            "UPDATE usuarios SET deletion_requested = 1 WHERE id = ?",
            (session["user_id"],),
        )
        db.commit()
        flash(
            "Solicitação de exclusão registrada. Entraremos em contato em breve.",
            "success",
        )
        return redirect(
            url_for(
                "dashboard_cliente"
                if session.get("user_type") == "cliente"
                else "dashboard"
            )
        )

    return render_template("excluir_conta.html")


@app.route("/profissionais")
def profissionais():
    search = request.args.get("q", "").strip()
    category = request.args.get("categoria", "").strip()
    provider_type = request.args.get("tipo", "").strip()
    if provider_type not in {"profissional", "empresa"}:
        provider_type = ""
    city = request.args.get("cidade", "").strip()
    online_only = request.args.get("online") == "1"
    min_rating = request.args.get("avaliacao", "").strip()

    providers = []
    favorite_ids = set()
    if session.get("user_type") == "cliente":
        db = get_db()
        rows = db.execute(
            "SELECT profissional_id FROM favoritos WHERE cliente_id = ?",
            (session["user_id"],),
        ).fetchall()
        favorite_ids = {row["profissional_id"] for row in rows}

    try:
        minimum_rating = float(min_rating) if min_rating else None
    except ValueError:
        minimum_rating = None

    for provider in get_providers(
        search=search, category=category, city=city, online_only=online_only
    ):
        if provider_type and provider["tipo"] != provider_type:
            continue
        provider_data = enrich_provider(provider)
        provider_data["recommendation_score"] = get_provider_recommendation_score(
            provider_data, requested_category=category
        )
        if minimum_rating and (
            provider_data["rating"] is None or provider_data["rating"] < minimum_rating
        ):
            continue
        provider_data["is_favorite"] = provider["id"] in favorite_ids
        provider_data["online"] = bool(
            provider_data.get("online") or provider["id"] in online_users
        )
        providers.append(provider_data)

    providers.sort(key=lambda item: item["recommendation_score"], reverse=True)

    return render_template(
        "profissionais.html",
        providers=providers,
        search=search,
        category=category,
        city=city,
        online_only=online_only,
        min_rating=min_rating,
        provider_type=provider_type,
    )


def render_public_provider_profile(provider_id, expected_type):
    provider = get_user_by_id(provider_id)
    if (
        not provider
        or provider["tipo"] != expected_type
        or not is_provider_active(provider)
    ):
        flash("Perfil não encontrado ou indisponível.", "error")
        return redirect(url_for("profissionais"))
    provider_data = enrich_provider(provider)
    company_services = (
        get_company_services(provider_id) if expected_type == "empresa" else []
    )
    provider_data["online"] = bool(
        provider_data.get("online") or provider_id in online_users
    )
    return render_template(
        "public/perfil_prestador.html",
        provider=provider_data,
        prestador=provider_data,
        company_services=company_services,
        online_users=online_users,
    )


@app.route("/profissional/<int:provider_id>")
def perfil_publico_profissional(provider_id):
    return render_public_provider_profile(provider_id, "profissional")


@app.route("/empresa/<int:provider_id>")
def perfil_publico_empresa(provider_id):
    return render_public_provider_profile(provider_id, "empresa")


@app.route("/solicitar-servico/<int:provider_id>", methods=["GET", "POST"])
def solicitar_servico(provider_id):
    if "user_id" not in session:
        flash("Faça login para solicitar um serviço.", "error")
        return redirect(url_for("auth.login"))

    if session.get("user_type") != "cliente":
        flash("Apenas clientes podem solicitar serviços.", "error")
        return redirect(url_for("profissionais"))

    provider = get_user_by_id(provider_id)
    if not provider or provider["tipo"] not in {"profissional", "empresa"}:
        flash("Profissional ou empresa não encontrado(a).", "error")
        return redirect(url_for("profissionais"))
    if not is_provider_active(provider):
        flash("Este profissional ainda não está disponível para solicitações.", "error")
        return redirect(url_for("profissionais"))

    conversation_id = request.args.get("conversation_id", type=int)
    if conversation_id:
        db = get_db()
        participant = db.execute(
            "SELECT 1 FROM conversa_participantes WHERE conversa_id = ? AND usuario_id = ?",
            (conversation_id, session["user_id"]),
        ).fetchone()
        if not participant:
            flash("Esta conversa não pertence ao usuário autenticado.", "error")
            return redirect(url_for("dashboard"))
        other_participant = db.execute(
            "SELECT usuario_id FROM conversa_participantes WHERE conversa_id = ? AND usuario_id != ?",
            (conversation_id, session["user_id"]),
        ).fetchone()
        if other_participant and other_participant["usuario_id"] != provider_id:
            flash(
                "A conversa selecionada não corresponde ao prestador informado.",
                "error",
            )
            return redirect(url_for("dashboard"))

    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return render_template(
                "solicitar_servico.html",
                provider=provider,
                conversation_id=conversation_id,
            )

        categoria = request.form.get("categoria", "").strip()
        descricao = request.form.get("descricao", "").strip()
        valor = request.form.get("valor", "").strip()

        if not categoria or not descricao:
            flash("Informe categoria e descrição do serviço.", "error")
            return render_template(
                "solicitar_servico.html",
                provider=provider,
                conversation_id=conversation_id,
            )

        valor_real, value_error = validate_service_value(valor)
        if value_error:
            flash(value_error, "error")
            return render_template(
                "solicitar_servico.html",
                provider=provider,
                conversation_id=conversation_id,
            )

        db = get_db()
        begin_serialized_write("servicos")
        existing_service = get_active_service_for_pair(
            db, session["user_id"], provider_id
        )
        if existing_service:
            flash(
                "Já existe um serviço em andamento com este prestador. Acesse o chat do serviço existente.",
                "info",
            )
            return redirect(url_for("servico_chat", service_id=existing_service["id"]))

        cursor = db.execute(
            "INSERT INTO servicos (cliente_id, profissional_id, categoria, descricao, status, valor, data_solicitacao, cliente_confirmou_conclusao, profissional_confirmou_conclusao) VALUES (?, ?, ?, ?, ?, ?, datetime('now'), 0, 0) RETURNING id",
            (
                session["user_id"],
                provider_id,
                categoria,
                descricao,
                "Pendente",
                valor_real,
            ),
        )
        service_id = cursor.fetchone()["id"]

        admin = db.execute(
            "SELECT id, nome FROM usuarios WHERE tipo = ? LIMIT 1", (ADMIN_USER_TYPE,)
        ).fetchone()
        sender_id = admin["id"] if admin else session["user_id"]
        sender_name = admin["nome"] if admin else session.get("user_name", "Usuário")

        db.execute(
            "INSERT INTO mensagens (servico_id, remetente_id, mensagem, criado_em) VALUES (?, ?, ?, datetime('now'))",
            (service_id, sender_id, "Solicitação criada com sucesso."),
        )
        db.commit()

        payload = {
            "service_id": service_id,
            "remetente_id": sender_id,
            "usuario": sender_name,
            "mensagem": "Solicitação criada com sucesso.",
            "criado_em": "Agora",
        }
        socketio.emit("nova_mensagem", payload, to=f"service_{service_id}")

        flash("Solicitação enviada com sucesso.", "success")
        return redirect(url_for("servico_chat", service_id=service_id))

    return render_template(
        "solicitar_servico.html", provider=provider, conversation_id=conversation_id
    )


@app.route("/meus-servicos")
def meus_servicos():
    if "user_id" not in session:
        flash("Faça login para ver seus serviços.", "error")
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    user_type = session["user_type"]
    user = get_user_by_id(user_id)
    provider_active = True
    if user_type in ("profissional", "empresa"):
        provider_active = is_provider_active(user)

    services = []
    for service in get_services_for_user(user_id, user_type):
        service_data = dict(service)
        if user_type == "cliente":
            service_data["partner_name"] = service["profissional_nome"]
            service_data["partner_role"] = service["profissional_tipo"]
        else:
            service_data["partner_name"] = service["cliente_nome"]
            service_data["partner_role"] = service["cliente_tipo"]

        service_data["effective_status"] = calculate_service_effective_status(
            service_data
        )
        service_data["reviewed"] = user_has_reviewed_service(service["id"])
        service_data["can_review"] = (
            user_type == "cliente"
            and service_data["effective_status"] == "Concluído"
            and not service_data["reviewed"]
        )
        services.append(service_data)

    return render_template(
        "meus_servicos.html",
        services=services,
        user_type=user_type,
        provider_active=provider_active,
    )


@app.route("/servico/<int:service_id>/propor-valor", methods=["POST"])
def propor_valor_servico(service_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("meus_servicos"))

    if "user_id" not in session:
        flash("Faça login para propor um novo valor.", "error")
        return redirect(url_for("auth.login"))

    begin_serialized_write("servicos")
    begin_serialized_write("servico_propostas_valor")
    service = get_service_by_id(service_id)
    if not service:
        flash("Serviço não encontrado.", "error")
        return redirect(url_for("meus_servicos"))

    if session["user_id"] not in {service["cliente_id"], service["profissional_id"]}:
        flash("Você não pode alterar o valor deste serviço.", "error")
        return redirect(url_for("meus_servicos"))

    if calculate_service_effective_status(service) in {"Concluído", "Cancelado"}:
        flash(
            "Não é possível alterar o valor de um serviço concluído ou cancelado.",
            "error",
        )
        return redirect(url_for("meus_servicos"))

    existing_proposal = get_value_proposal_for_service(service_id)
    if existing_proposal and existing_proposal["estado"] == "Pendente":
        flash("Já existe uma proposta de valor pendente para este serviço.", "error")
        return redirect(url_for("meus_servicos"))

    valor = request.form.get("valor", "").strip()
    valor_real, value_error = validate_service_value(valor)
    if value_error:
        flash(value_error, "error")
        return redirect(url_for("meus_servicos"))

    db = get_db()
    db.execute(
        "INSERT INTO servico_propostas_valor (servico_id, valor_anterior, valor_proposto, proponente_id, estado, criado_em) VALUES (?, ?, ?, ?, 'Pendente', datetime('now'))",
        (service_id, service["valor"], valor_real, session["user_id"]),
    )
    db.commit()
    flash("Proposta de alteração de valor registrada com sucesso.", "success")
    return redirect(url_for("servico_chat", service_id=service_id))


@app.route(
    "/servico/<int:service_id>/proposta-valor/<int:proposal_id>/aceitar",
    methods=["POST"],
)
def aceitar_proposta_valor(service_id, proposal_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("meus_servicos"))

    if "user_id" not in session:
        flash("Faça login para responder à proposta.", "error")
        return redirect(url_for("auth.login"))

    begin_serialized_write("servicos")
    begin_serialized_write("servico_propostas_valor")
    service = get_service_by_id(service_id)
    proposal = get_value_proposal_by_id(proposal_id)
    if not service or not proposal or proposal["servico_id"] != service_id:
        flash("Proposta não encontrada.", "error")
        return redirect(url_for("meus_servicos"))

    if calculate_service_effective_status(service) in {"Concluído", "Cancelado"}:
        flash(
            "Não é possível responder a propostas de um serviço concluído ou cancelado.",
            "error",
        )
        return redirect(url_for("meus_servicos"))

    if proposal["estado"] != "Pendente":
        flash("Esta proposta já foi respondida.", "error")
        return redirect(url_for("servico_chat", service_id=service_id))

    if session["user_id"] not in {service["cliente_id"], service["profissional_id"]}:
        flash("Você não tem permissão para responder a esta proposta.", "error")
        return redirect(url_for("meus_servicos"))

    if session["user_id"] == proposal["proponente_id"]:
        flash("Você não pode aceitar a própria proposta.", "error")
        return redirect(url_for("servico_chat", service_id=service_id))

    if (
        session["user_id"] == service["cliente_id"]
        and proposal["proponente_id"] == service["cliente_id"]
    ):
        flash(
            "Somente o outro participante pode aceitar ou recusar esta proposta.",
            "error",
        )
        return redirect(url_for("servico_chat", service_id=service_id))

    if (
        session["user_id"] == service["profissional_id"]
        and proposal["proponente_id"] == service["profissional_id"]
    ):
        flash(
            "Somente o outro participante pode aceitar ou recusar esta proposta.",
            "error",
        )
        return redirect(url_for("servico_chat", service_id=service_id))

    db = get_db()
    previous_value = service["valor"]
    new_value = proposal["valor_proposto"]
    db.execute(
        "UPDATE servico_propostas_valor SET estado = 'Aceita', respondido_em = datetime('now') WHERE id = ?",
        (proposal_id,),
    )
    db.execute(
        "UPDATE servicos SET valor = ?, valor_historico = COALESCE(valor_historico, '') || ? WHERE id = ?",
        (
            new_value,
            f"|{previous_value}->{new_value}@{db.execute('select datetime(\'now\')').fetchone()[0]}",
            service_id,
        ),
    )
    db.commit()
    flash("Proposta de valor aceita com sucesso.", "success")
    return redirect(url_for("servico_chat", service_id=service_id))


@app.route(
    "/servico/<int:service_id>/proposta-valor/<int:proposal_id>/recusar",
    methods=["POST"],
)
def recusar_proposta_valor(service_id, proposal_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("meus_servicos"))

    if "user_id" not in session:
        flash("Faça login para responder à proposta.", "error")
        return redirect(url_for("auth.login"))

    begin_serialized_write("servicos")
    begin_serialized_write("servico_propostas_valor")
    service = get_service_by_id(service_id)
    proposal = get_value_proposal_by_id(proposal_id)
    if not service or not proposal or proposal["servico_id"] != service_id:
        flash("Proposta não encontrada.", "error")
        return redirect(url_for("meus_servicos"))

    if calculate_service_effective_status(service) in {"Concluído", "Cancelado"}:
        flash(
            "Não é possível responder a propostas de um serviço concluído ou cancelado.",
            "error",
        )
        return redirect(url_for("meus_servicos"))

    if proposal["estado"] != "Pendente":
        flash("Esta proposta já foi respondida.", "error")
        return redirect(url_for("servico_chat", service_id=service_id))

    if session["user_id"] not in {service["cliente_id"], service["profissional_id"]}:
        flash("Você não tem permissão para responder a esta proposta.", "error")
        return redirect(url_for("meus_servicos"))

    if session["user_id"] == proposal["proponente_id"]:
        flash(
            "Somente o outro participante pode aceitar ou recusar esta proposta.",
            "error",
        )
        return redirect(url_for("servico_chat", service_id=service_id))

    db = get_db()
    db.execute(
        "UPDATE servico_propostas_valor SET estado = 'Recusada', respondido_em = datetime('now') WHERE id = ?",
        (proposal_id,),
    )
    db.commit()
    flash("Proposta de valor recusada.", "success")
    return redirect(url_for("servico_chat", service_id=service_id))


@app.route("/servico/<int:service_id>/atualizar-status", methods=["POST"])
def atualizar_status_servico(service_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("meus_servicos"))

    if "user_id" not in session:
        flash("Faça login para atualizar o serviço.", "error")
        return redirect(url_for("auth.login"))

    if session.get("user_type") not in ("profissional", "empresa"):
        flash("Apenas prestadores podem atualizar o status do serviço.", "error")
        return redirect(url_for("meus_servicos"))

    user = get_user_by_id(session["user_id"])
    if not is_provider_active(user):
        flash(
            "Seu perfil está pendente de aprovação. Atualização de serviços não está disponível.",
            "error",
        )
        return redirect(url_for("meus_servicos"))

    begin_serialized_write("servicos")
    service = get_service_by_id(service_id)
    if not service or service["profissional_id"] != session["user_id"]:
        flash("Serviço não encontrado ou sem permissão.", "error")
        return redirect(url_for("meus_servicos"))

    new_status = request.form.get("new_status", "").strip()
    if new_status not in (
        "Aceito",
        "Em andamento",
        "Aguardando confirmação",
    ):
        flash("Status inválido.", "error")
        return redirect(url_for("meus_servicos"))

    current_status = calculate_service_effective_status(service)
    if not service_is_transition_allowed(current_status, new_status):
        flash("Esta transição de status não é permitida.", "error")
        return redirect(url_for("meus_servicos"))

    if current_status == "Pendente" and new_status != "Aceito":
        flash("O serviço deve ser aceito primeiro.", "error")
        return redirect(url_for("meus_servicos"))
    if current_status == "Aceito" and new_status != "Em andamento":
        flash("O serviço deve ser iniciado antes de ficar em andamento.", "error")
        return redirect(url_for("meus_servicos"))
    if current_status == "Em andamento" and new_status not in {
        "Aguardando confirmação",
    }:
        flash(
            "O serviço deve passar para confirmação de conclusão após estar em andamento.",
            "error",
        )
        return redirect(url_for("meus_servicos"))
    if current_status in {"Concluído", "Cancelado"}:
        flash("Este serviço não pode mais ter seu status alterado.", "error")
        return redirect(url_for("meus_servicos"))

    db = get_db()
    db.execute("UPDATE servicos SET status = ? WHERE id = ?", (new_status, service_id))
    db.commit()
    flash(f"Status do serviço atualizado para {new_status}.", "success")
    return redirect(url_for("meus_servicos"))


@app.route("/servico/<int:service_id>/confirmar-conclusao", methods=["POST"])
def confirmar_conclusao_service(service_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("meus_servicos"))

    if "user_id" not in session:
        flash("Faça login para confirmar a conclusão.", "error")
        return redirect(url_for("auth.login"))

    begin_serialized_write("servicos")
    service = get_service_by_id(service_id)
    if not service:
        flash("Serviço não encontrado.", "error")
        return redirect(url_for("meus_servicos"))

    if session["user_id"] not in {service["cliente_id"], service["profissional_id"]}:
        flash("Você não tem permissão para realizar esta ação.", "error")
        return redirect(url_for("meus_servicos"))

    if calculate_service_effective_status(service) not in {
        "Aguardando confirmação",
        "Em andamento",
    }:
        flash("Este serviço não está em condição de confirmação.", "error")
        return redirect(url_for("meus_servicos"))

    db = get_db()
    if session["user_id"] == service["cliente_id"]:
        if service["cliente_confirmou_conclusao"]:
            flash("Você já confirmou a conclusão deste serviço.", "info")
            return redirect(url_for("meus_servicos"))
        db.execute(
            "UPDATE servicos SET cliente_confirmou_conclusao = 1, status = 'Aguardando confirmação' WHERE id = ?",
            (service_id,),
        )
    elif session["user_id"] == service["profissional_id"]:
        if service["profissional_confirmou_conclusao"]:
            flash("Você já confirmou a conclusão deste serviço.", "info")
            return redirect(url_for("meus_servicos"))
        db.execute(
            "UPDATE servicos SET profissional_confirmou_conclusao = 1, status = 'Aguardando confirmação' WHERE id = ?",
            (service_id,),
        )
    else:
        flash("Ação inválida.", "error")
        return redirect(url_for("meus_servicos"))

    db.commit()
    updated_service = get_service_by_id(service_id)
    if calculate_service_effective_status(updated_service) == "Concluído":
        db.execute(
            "UPDATE servicos SET status = 'Concluído', data_conclusao = datetime('now') WHERE id = ?",
            (service_id,),
        )
        db.commit()
        flash("Serviço concluído com sucesso.", "success")
    else:
        flash(
            "Confirmação registrada. Aguardando a confirmação da outra parte.",
            "success",
        )
    return redirect(url_for("meus_servicos"))


@app.route("/servico/<int:service_id>/cancelar", methods=["POST"])
def cancelar_servico(service_id):
    if not validate_csrf_token():
        flash("Token de segurança inválido. Tente novamente.", "error")
        return redirect(url_for("meus_servicos"))

    if "user_id" not in session:
        flash("Faça login para cancelar o serviço.", "error")
        return redirect(url_for("auth.login"))

    begin_serialized_write("servicos")
    service = get_service_by_id(service_id)
    if not service:
        flash("Serviço não encontrado.", "error")
        return redirect(url_for("meus_servicos"))

    if session["user_id"] not in {service["cliente_id"], service["profissional_id"]}:
        flash("Você não tem permissão para cancelar este serviço.", "error")
        return redirect(url_for("meus_servicos"))

    if not service_can_be_cancelled(service):
        flash("Este serviço não pode mais ser cancelado.", "error")
        return redirect(url_for("meus_servicos"))

    motivo = request.form.get("motivo_cancelamento", "").strip()
    if not motivo:
        flash("Informe o motivo do cancelamento.", "error")
        return redirect(url_for("meus_servicos"))

    db = get_db()
    db.execute(
        "UPDATE servicos SET status = 'Cancelado', motivo_cancelamento = ?, data_cancelamento = datetime('now') WHERE id = ?",
        (motivo, service_id),
    )
    db.commit()
    flash("Serviço cancelado com sucesso.", "success")
    return redirect(url_for("meus_servicos"))


@app.route("/avaliar/<int:service_id>", methods=["GET", "POST"])
def avaliar(service_id):
    if "user_id" not in session:
        flash("Faça login para avaliar um serviço.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        begin_serialized_write("servicos")
    service = get_service_by_id(service_id)
    if not service or service["cliente_id"] != session["user_id"]:
        flash("Serviço não encontrado ou sem permissão.", "error")
        return redirect(url_for("meus_servicos"))

    if calculate_service_effective_status(service) != "Concluído":
        flash("Somente serviços concluídos podem ser avaliados.", "error")
        return redirect(url_for("meus_servicos"))

    if user_has_reviewed_service(service_id):
        flash("Este serviço já foi avaliado.", "info")
        return redirect(url_for("meus_servicos"))

    if request.method == "POST":
        if not validate_csrf_token():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return render_template("avaliar.html", service=service)

        begin_serialized_write("avaliacoes")
        if user_has_reviewed_service(service_id):
            flash("Este serviço já foi avaliado.", "info")
            return redirect(url_for("meus_servicos"))

        nota = request.form.get("nota", "")
        comentario = request.form.get("comentario", "").strip()

        try:
            nota_int = int(nota)
        except ValueError:
            nota_int = 0

        if nota_int < 1 or nota_int > 5:
            flash("Escolha uma nota entre 1 e 5.", "error")
            return render_template("avaliar.html", service=service)

        db = get_db()
        db.execute(
            "INSERT INTO avaliacoes (cliente_id, profissional_id, nota, comentario, servico_id, criado_em) VALUES (?, ?, ?, ?, ?, datetime('now'))",
            (
                session["user_id"],
                service["profissional_id"],
                nota_int,
                comentario,
                service_id,
            ),
        )
        db.commit()
        flash("Avaliação registrada. Obrigado pelo feedback!", "success")
        return redirect(url_for("meus_servicos"))

    return render_template("avaliar.html", service=service)


@socketio.on("connect")
def handle_connect(auth=None):
    with socket_lifecycle_lock:
        user = get_authenticated_socket_user()
        if not user:
            return False
        register_socket(user["id"], request.sid)
        db = get_db()
        db.execute(
            "UPDATE usuarios SET status_online = 'online', ultimo_acesso = datetime('now') WHERE id = ?",
            (user["id"],),
        )
        db.commit()
        join_room("global")
        join_room(f"user_{user['id']}")
        socketio.emit(
            "usuario_online",
            {"id": user["id"], "nome": user["nome"], "tipo": user["tipo"]},
            to="global",
        )


@socketio.on("join_conversation")
def handle_join_conversation(payload):
    user = get_authenticated_socket_user()
    conversation_id = payload.get("conversation_id") if isinstance(payload, dict) else None
    user_id = user["id"] if user else None

    if not user_id or type(conversation_id) is not int or conversation_id <= 0:
        return

    db = get_db()
    participant = db.execute(
        "SELECT 1 FROM conversa_participantes WHERE conversa_id = ? AND usuario_id = ?",
        (conversation_id, user_id),
    ).fetchone()
    if participant:
        join_room(f"conversation_{conversation_id}")


@socketio.on("disconnect")
def handle_disconnect():
    user_id, remaining_connections = unregister_socket(request.sid)
    if user_id and remaining_connections == 0:
        online_users.discard(user_id)
        db = get_db()
        db.execute(
            "UPDATE usuarios SET status_online = 'offline', ultimo_acesso = datetime('now') WHERE id = ?",
            (user_id,),
        )
        db.commit()
        socketio.emit("usuario_offline", {"id": user_id}, to="global")


@socketio.on("join_service")
def handle_join_service(payload):
    user = get_authenticated_socket_user()
    service_id = payload.get("service_id") if isinstance(payload, dict) else None
    user_id = user["id"] if user else None

    if not user_id or type(service_id) is not int or service_id <= 0:
        return

    service = get_service_by_id(service_id)
    if not service:
        return

    if user_can_access_service_chat(
        user_id,
        service_id,
        session.get("user_type"),
    ):
        join_room(f"service_{service_id}")


@socketio.on("mensagem_lida")
def handle_mensagem_lida(payload):
    user = get_authenticated_socket_user()
    user_id = user["id"] if user else None
    if not user_id or not isinstance(payload, dict):
        return

    conversation_id = payload.get("conversation_id")
    if type(conversation_id) is not int or conversation_id <= 0:
        return

    db = get_db()
    participants = db.execute(
        "SELECT usuario_id FROM conversa_participantes WHERE conversa_id = ?",
        (conversation_id,),
    ).fetchall()
    participant_ids = {row["usuario_id"] for row in participants}
    if not participants or user_id not in participant_ids:
        return

    db.execute(
        "UPDATE conversa_mensagens SET lida = 1 "
        "WHERE conversa_id = ? AND remetente_id != ? AND lida = 0",
        (conversation_id, user_id),
    )
    db.commit()
    safe_payload = {"conversation_id": conversation_id, "user_id": user_id}

    for participant_id in participant_ids:
        socketio.emit(
            "mensagem_lida", safe_payload, to=f"user_{participant_id}"
        )


if __name__ == "__main__":
    if DEVELOPMENT:
        threading.Timer(1.0, lambda: open_browser(PORT)).start()
    try:
        socketio.run(
            app,
            debug=DEBUG,
            use_reloader=False,
            host="0.0.0.0",
            port=PORT,
            allow_unsafe_werkzeug=DEVELOPMENT,
        )
    except OSError as exc:
        print(f"Erro ao iniciar o servidor: {exc}")
        if "address already in use" in str(exc).lower():
            print(
                f"Porta {PORT} já está em uso. Use outra porta definindo a variável de ambiente PORT ou encerrando o processo que ocupa essa porta."
            )
        raise
