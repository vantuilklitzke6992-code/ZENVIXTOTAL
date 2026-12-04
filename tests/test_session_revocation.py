import uuid

from werkzeug.security import check_password_hash, generate_password_hash

import app as app_module
from utils.db import get_db
from utils.presence import online_users, socket_connection_count


OLD_PASSWORD = "Initial-password-4"
NEW_PASSWORD = "Replacement-password-8"


def make_account(password=OLD_PASSWORD):
    email = f"session-revocation-{uuid.uuid4().hex}@example.test"
    with app_module.app.app_context():
        db = get_db()
        user_id = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo, approval_status) "
            "VALUES (?, ?, ?, 'cliente', 'Ativo') RETURNING id",
            ("Session Revocation", email, generate_password_hash(password)),
        ).fetchone()["id"]
        db.commit()
    return user_id, email


def current_auth_version(user_id):
    with app_module.app.app_context():
        return get_db().execute(
            "SELECT auth_version FROM usuarios WHERE id = ?", (user_id,)
        ).fetchone()["auth_version"]


def set_authenticated_session(client, user_id, csrf="session-test"):
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["auth_version"] = current_auth_version(user_id)
        session["_csrf_token"] = csrf


def change_password(client, current, replacement=NEW_PASSWORD, confirmation=None):
    return client.post(
        "/perfil/alterar-senha",
        data={
            "_csrf_token": "session-test",
            "senha_atual": current,
            "nova_senha": replacement,
            "confirm_nova_senha": confirmation or replacement,
        },
    )


def login(email, password):
    client = app_module.app.test_client()
    client.get("/login")
    with client.session_transaction() as session:
        csrf = session["_csrf_token"]
    response = client.post(
        "/login",
        data={"_csrf_token": csrf, "email": email, "senha": password},
    )
    return client, response


def test_password_change_revokes_all_http_sessions_and_old_password():
    user_id, email = make_account()
    changing_session = app_module.app.test_client()
    older_session = app_module.app.test_client()
    set_authenticated_session(changing_session, user_id)
    set_authenticated_session(older_session, user_id)

    response = change_password(changing_session, OLD_PASSWORD)

    assert response.status_code == 302
    assert response.location.endswith("/login")
    assert current_auth_version(user_id) == 1
    with changing_session.session_transaction() as session:
        assert "user_id" not in session

    old_session_response = older_session.get("/perfil")
    assert old_session_response.status_code == 302
    assert old_session_response.location.endswith("/login")
    with older_session.session_transaction() as session:
        assert "user_id" not in session

    with app_module.app.app_context():
        stored_hash = get_db().execute(
            "SELECT senha FROM usuarios WHERE id = ?", (user_id,)
        ).fetchone()["senha"]
    assert check_password_hash(stored_hash, NEW_PASSWORD)

    old_login_client, old_login_response = login(email, OLD_PASSWORD)
    assert old_login_response.status_code == 302
    with old_login_client.session_transaction() as session:
        assert "user_id" not in session

    new_login_client, new_login_response = login(email, NEW_PASSWORD)
    assert new_login_response.status_code == 302
    with new_login_client.session_transaction() as session:
        assert session["user_id"] == user_id
        assert session["auth_version"] == 1


def test_invalid_password_change_keeps_existing_http_sessions_valid():
    user_id, _email = make_account()
    changing_session = app_module.app.test_client()
    other_session = app_module.app.test_client()
    set_authenticated_session(changing_session, user_id)
    set_authenticated_session(other_session, user_id)

    response = change_password(changing_session, "wrong-current-password")

    assert response.status_code == 200
    assert current_auth_version(user_id) == 0
    with changing_session.session_transaction() as session:
        assert session["user_id"] == user_id
    assert other_session.get("/perfil").status_code == 200
    with other_session.session_transaction() as session:
        assert session["user_id"] == user_id


def test_password_change_disconnects_only_target_users_socket_rooms():
    user_id, email = make_account()
    other_user_id, _other_email = make_account()
    changing_session = app_module.app.test_client()
    old_socket_http = app_module.app.test_client()
    other_socket_http = app_module.app.test_client()
    set_authenticated_session(changing_session, user_id)
    set_authenticated_session(old_socket_http, user_id)
    set_authenticated_session(other_socket_http, other_user_id)

    with app_module.app.app_context():
        db = get_db()
        conversation_id = db.execute(
            "INSERT INTO conversas (criado_em) VALUES (datetime('now')) RETURNING id"
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO conversa_participantes (conversa_id, usuario_id) VALUES (?, ?)",
            (conversation_id, user_id),
        )
        db.execute(
            "INSERT INTO conversa_participantes (conversa_id, usuario_id) VALUES (?, ?)",
            (conversation_id, other_user_id),
        )
        db.commit()

    old_socket = app_module.socketio.test_client(
        app_module.app, flask_test_client=old_socket_http
    )
    other_socket = app_module.socketio.test_client(
        app_module.app, flask_test_client=other_socket_http
    )
    assert old_socket.is_connected()
    assert other_socket.is_connected()

    old_socket.get_received()
    other_socket.get_received()
    old_socket.emit("join_conversation", {"conversation_id": conversation_id})
    other_socket.emit("join_conversation", {"conversation_id": conversation_id})
    old_socket.get_received()
    other_socket.get_received()

    app_module.socketio.emit(
        "private_before_password_change",
        {"conversation_id": conversation_id},
        to=f"conversation_{conversation_id}",
    )
    assert "private_before_password_change" in {
        packet["name"] for packet in old_socket.get_received()
    }
    assert "private_before_password_change" in {
        packet["name"] for packet in other_socket.get_received()
    }

    response = change_password(changing_session, OLD_PASSWORD)

    assert response.status_code == 302
    assert not old_socket.is_connected()
    assert other_socket.is_connected()
    assert socket_connection_count(user_id) == 0
    assert socket_connection_count(other_user_id) == 1
    assert user_id not in online_users
    assert other_user_id in online_users
    with app_module.app.app_context():
        presence = get_db().execute(
            "SELECT status_online FROM usuarios WHERE id IN (?, ?) ORDER BY id",
            (user_id, other_user_id),
        ).fetchall()
    assert [row["status_online"] for row in presence] == ["offline", "online"]

    app_module.socketio.emit(
        "private_after_password_change",
        {"conversation_id": conversation_id},
        to=f"conversation_{conversation_id}",
    )
    assert "private_after_password_change" in {
        packet["name"] for packet in other_socket.get_received()
    }

    new_login_client, new_login_response = login(email, NEW_PASSWORD)
    assert new_login_response.status_code == 302
    new_socket = app_module.socketio.test_client(
        app_module.app, flask_test_client=new_login_client
    )
    assert new_socket.is_connected()
    new_socket.emit("join_conversation", {"conversation_id": conversation_id})
    new_socket.get_received()
    app_module.socketio.emit(
        "private_after_new_login",
        {"conversation_id": conversation_id},
        to=f"conversation_{conversation_id}",
    )
    assert "private_after_new_login" in {
        packet["name"] for packet in new_socket.get_received()
    }

    other_socket.disconnect()
    new_socket.disconnect()
