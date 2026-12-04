import uuid
import os
from pathlib import Path

import pytest
import threading
import time
from werkzeug.security import generate_password_hash

import app as app_module
from utils.db import get_db
from utils.presence import (
    online_users,
    register_socket,
    socket_connection_count,
    unregister_socket,
)


def make_user(account_type="cliente", approval="Ativo", password="Correct-horse-9"):
    email = f"hardening-{uuid.uuid4().hex}@example.test"
    with app_module.app.app_context():
        db = get_db()
        user_id = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo, approval_status) "
            "VALUES (?, ?, ?, ?, ?) RETURNING id",
            ("Hardening Test", email, generate_password_hash(password), account_type, approval),
        ).fetchone()["id"]
        db.commit()
    return user_id, email, password


def set_session(client, user_id, csrf="csrf-test", version=0):
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["auth_version"] = version
        session["_csrf_token"] = csrf


def make_service(client_id, provider_id, status):
    with app_module.app.app_context():
        db = get_db()
        service_id = db.execute(
            "INSERT INTO servicos (cliente_id, profissional_id, status) "
            "VALUES (?, ?, ?) RETURNING id",
            (client_id, provider_id, status),
        ).fetchone()["id"]
        db.commit()
    return service_id


def read_service_status(service_id):
    with app_module.app.app_context():
        return get_db().execute(
            "SELECT status FROM servicos WHERE id = ?", (service_id,)
        ).fetchone()["status"]


@pytest.mark.parametrize("value,valid", [
    (None, True), ("", True), ("  ", True), ("0", True),
    ("10.25", True), ("-1", False), ("NaN", False),
    ("Infinity", False), ("-Infinity", False), ("1000000000", False),
])
def test_service_value_validation(value, valid):
    parsed, error = app_module.validate_service_value(value)
    assert (error is None) is valid
    if valid and value not in (None, "", "  "):
        assert parsed >= 0


def test_unknown_service_states_are_not_normalized_to_pending():
    assert app_module.normalize_service_status({"status": "Mystery"}) is None
    assert not app_module.service_is_transition_allowed("Mystery", "Aceito")
    assert not app_module.service_is_transition_allowed("Em andamento", "Concluído")
    assert app_module.service_is_transition_allowed("Em andamento", "Aguardando confirmação")
    assert not app_module.service_is_transition_allowed("Recusado", "Aceito")


@pytest.mark.parametrize("status", [
    "Pendente", "Aceito", "Em andamento", "Aguardando confirma\u00e7\u00e3o", "Negociando",
])
def test_active_service_lookup_includes_each_open_status(status):
    client_id, _, _ = make_user()
    provider_id, _, _ = make_user("profissional")
    with app_module.app.app_context():
        db = get_db()
        service_id = db.execute(
            "INSERT INTO servicos (cliente_id, profissional_id, status) "
            "VALUES (?, ?, ?) RETURNING id", (client_id, provider_id, status),
        ).fetchone()["id"]
        db.commit()
        found = app_module.get_active_service_for_pair(db, client_id, provider_id)
        assert found["id"] == service_id
        db.execute("UPDATE servicos SET status = 'Conclu\u00eddo' WHERE id = ?", (service_id,))
        assert app_module.get_active_service_for_pair(db, client_id, provider_id) is None


def test_provider_cannot_skip_both_completion_confirmations():
    client_id, _, _ = make_user()
    provider_id, _, _ = make_user("profissional")
    with app_module.app.app_context():
        db = get_db()
        service_id = db.execute(
            "INSERT INTO servicos (cliente_id, profissional_id, status, "
            "cliente_confirmou_conclusao, profissional_confirmou_conclusao) "
            "VALUES (?, ?, 'Em andamento', 0, 0) RETURNING id",
            (client_id, provider_id),
        ).fetchone()["id"]
        db.commit()
    with app_module.app.test_client() as client:
        set_session(client, provider_id)
        response = client.post(
            f"/servico/{service_id}/atualizar-status",
            data={"_csrf_token": "csrf-test", "new_status": "Conclu\u00eddo"},
        )
        assert response.status_code == 302
    with app_module.app.app_context():
        row = get_db().execute(
            "SELECT status, cliente_confirmou_conclusao, "
            "profissional_confirmou_conclusao FROM servicos WHERE id = ?",
            (service_id,),
        ).fetchone()
        assert row["status"] == "Em andamento"
        assert row["cliente_confirmou_conclusao"] == 0
        assert row["profissional_confirmou_conclusao"] == 0


@pytest.mark.parametrize("status", ["Pendente", "Negociando"])
def test_provider_can_refuse_service_only_from_allowed_states(status):
    client_id, _, _ = make_user("cliente")
    provider_id, _, _ = make_user("profissional")
    service_id = make_service(client_id, provider_id, status)

    with app_module.app.test_client() as client:
        set_session(client, provider_id)
        response = client.post(
            f"/servico/{service_id}/recusar",
            data={"_csrf_token": "csrf-test"},
        )

    assert response.status_code == 302
    assert read_service_status(service_id) == "Recusado"


@pytest.mark.parametrize("status", [
    "Aceito",
    "Em andamento",
    "Aguardando confirmação",
    "Concluído",
    "Cancelado",
    "Recusado",
])
def test_provider_cannot_refuse_service_from_disallowed_states(status):
    client_id, _, _ = make_user("cliente")
    provider_id, _, _ = make_user("profissional")
    service_id = make_service(client_id, provider_id, status)

    with app_module.app.test_client() as client:
        set_session(client, provider_id)
        response = client.post(
            f"/servico/{service_id}/recusar",
            data={"_csrf_token": "csrf-test"},
        )

    assert response.status_code == 302
    assert read_service_status(service_id) == status


def test_non_owner_cannot_refuse_service():
    client_id, _, _ = make_user("cliente")
    owner_id, _, _ = make_user("profissional")
    other_provider_id, _, _ = make_user("profissional")
    service_id = make_service(client_id, owner_id, "Pendente")

    with app_module.app.test_client() as client:
        set_session(client, other_provider_id)
        response = client.post(
            f"/servico/{service_id}/recusar",
            data={"_csrf_token": "csrf-test"},
        )

    assert response.status_code == 302
    assert read_service_status(service_id) == "Pendente"


def test_client_cannot_refuse_service_as_provider():
    client_id, _, _ = make_user("cliente")
    provider_id, _, _ = make_user("profissional")
    service_id = make_service(client_id, provider_id, "Pendente")

    with app_module.app.test_client() as client:
        set_session(client, client_id)
        response = client.post(
            f"/servico/{service_id}/recusar",
            data={"_csrf_token": "csrf-test"},
        )

    assert response.status_code == 302
    assert read_service_status(service_id) == "Pendente"


def test_inactive_provider_cannot_refuse_service():
    client_id, _, _ = make_user("cliente")
    provider_id, _, _ = make_user("profissional", approval="Pendente")
    service_id = make_service(client_id, provider_id, "Pendente")

    with app_module.app.test_client() as client:
        set_session(client, provider_id)
        response = client.post(
            f"/servico/{service_id}/recusar",
            data={"_csrf_token": "csrf-test"},
        )

    assert response.status_code == 302
    assert read_service_status(service_id) == "Pendente"


def test_refusing_service_requires_valid_csrf_token():
    client_id, _, _ = make_user("cliente")
    provider_id, _, _ = make_user("profissional")
    service_id = make_service(client_id, provider_id, "Pendente")

    with app_module.app.test_client() as client:
        set_session(client, provider_id)
        response = client.post(
            f"/servico/{service_id}/recusar",
            data={"_csrf_token": "invalid-token"},
        )

    assert response.status_code == 400
    assert read_service_status(service_id) == "Pendente"


def test_only_approved_provider_types_are_eligible():
    assert not app_module.is_provider_active({"tipo": "admin", "approval_status": "Ativo"})
    assert not app_module.is_provider_active({"tipo": "profissional", "approval_status": None})
    assert not app_module.is_provider_active({"tipo": "empresa", "approval_status": "Pendente"})
    assert app_module.is_provider_active({"tipo": "profissional", "approval_status": "Ativo"})


def test_concurrent_service_check_and_insert_is_serialized():
    client_id, _, _ = make_user()
    provider_id, _, _ = make_user("profissional")
    start = threading.Barrier(2)
    errors = []

    def create_if_missing():
        try:
            start.wait(timeout=5)
            with app_module.app.app_context():
                db = get_db()
                app_module.begin_serialized_write("servicos")
                existing = app_module.get_active_service_for_pair(
                    db, client_id, provider_id
                )
                if not existing:
                    time.sleep(0.05)
                    db.execute(
                        "INSERT INTO servicos (cliente_id, profissional_id, status) "
                        "VALUES (?, ?, 'Pendente')", (client_id, provider_id),
                    )
                db.commit()
        except Exception as exc:  # surfaced in the main test thread
            errors.append(exc)

    threads = [threading.Thread(target=create_if_missing) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors
    assert all(not thread.is_alive() for thread in threads)
    with app_module.app.app_context():
        db = get_db()
        count = db.execute(
            "SELECT COUNT(*) AS total FROM servicos WHERE cliente_id = ? "
            "AND profissional_id = ? AND status IN ('Pendente', 'Aceito', "
            "'Em andamento', 'Aguardando confirma\u00e7\u00e3o', 'Negociando')",
            (client_id, provider_id),
        ).fetchone()["total"]
        assert count == 1


def test_presence_keeps_user_online_until_last_socket_disconnects():
    user_id = 987654321
    register_socket(user_id, "sid-one")
    register_socket(user_id, "sid-two")
    assert socket_connection_count(user_id) == 2
    disconnected_user, remaining = unregister_socket("sid-one")
    assert disconnected_user == user_id
    assert remaining == 1
    assert user_id in online_users
    disconnected_user, remaining = unregister_socket("sid-two")
    assert disconnected_user == user_id
    assert remaining == 0
    online_users.discard(user_id)


@pytest.mark.parametrize("approval", ["Pendente", "Recusado", "Removado", None])
def test_non_active_account_cannot_login(approval):
    _, email, password = make_user(approval=approval)
    with app_module.app.test_client() as client:
        client.get("/login")
        with client.session_transaction() as session:
            csrf = session["_csrf_token"]
        response = client.post("/login", data={
            "_csrf_token": csrf, "email": email, "senha": password,
        })
        assert response.status_code == 302
        with client.session_transaction() as session:
            assert "user_id" not in session


def test_login_rate_limit_and_success_reset():
    _, email, password = make_user()
    with app_module.app.test_client() as client:
        client.get("/login")
        with client.session_transaction() as session:
            csrf = session["_csrf_token"]
        for _ in range(7):
            response = client.post("/login", data={
                "_csrf_token": csrf, "email": email, "senha": "wrong-password",
            })
            assert response.status_code == 302
        blocked = client.post("/login", data={
            "_csrf_token": csrf, "email": email, "senha": "wrong-password",
        })
        assert blocked.status_code == 429

    # A fresh source/account pair can still authenticate; success clears the
    # counters associated with that pair.
    with app_module.app.test_client() as client:
        client.get("/login")
        with client.session_transaction() as session:
            csrf = session["_csrf_token"]
        response = client.post("/login", data={
            "_csrf_token": csrf, "email": email, "senha": password,
        }, environ_base={"REMOTE_ADDR": "192.0.2.42"})
        assert response.status_code == 302


def test_existing_session_is_revoked_after_account_removal():
    user_id, _, _ = make_user()
    with app_module.app.app_context():
        db = get_db()
        db.execute(
            "UPDATE usuarios SET approval_status = 'Removado', auth_version = 1 WHERE id = ?",
            (user_id,),
        )
        db.commit()
    with app_module.app.test_client() as client:
        set_session(client, user_id, version=0)
        response = client.get("/perfil")
        assert response.status_code == 302
        assert "/login" in response.location
        with client.session_transaction() as session:
            assert "user_id" not in session


def test_processed_deletion_cannot_leave_admin_privileges():
    admin_id, _, _ = make_user("admin")
    target_id, _, _ = make_user("admin")
    with app_module.app.app_context():
        db = get_db()
        db.execute("UPDATE usuarios SET deletion_requested = 1 WHERE id = ?", (target_id,))
        db.commit()
    with app_module.app.test_client() as client:
        set_session(client, admin_id, csrf="admin-delete")
        response = client.post(
            f"/admin/processar-exclusao/{target_id}",
            data={"_csrf_token": "admin-delete"},
        )
        assert response.status_code == 302
    with app_module.app.app_context():
        row = get_db().execute(
            "SELECT tipo, approval_status, auth_version, deletion_requested "
            "FROM usuarios WHERE id = ?", (target_id,),
        ).fetchone()
        assert row["tipo"] == "admin"
        assert row["approval_status"] == "Ativo"
        assert row["auth_version"] == 0
        assert row["deletion_requested"] == 1


def test_csrf_and_read_only_routes():
    user_id, _, _ = make_user()
    with app_module.app.test_client() as client:
        set_session(client, user_id)
        assert client.get("/logout").status_code == 405
        assert client.get("/conversar/999999").status_code == 405
        assert client.post("/presenca/heartbeat").status_code == 400
        assert client.post("/presenca/heartbeat", headers={
            "X-CSRF-Token": "invalid-token",
        }).status_code == 400
        assert client.post("/presenca/heartbeat", headers={
            "X-CSRF-Token": "csrf-test",
        }).status_code == 200
        assert client.post("/logout", data={"_csrf_token": "csrf-test"}).status_code == 302
        with client.session_transaction() as session:
            assert "user_id" not in session


def test_sqlite_connection_enforces_foreign_keys():
    with app_module.app.app_context():
        db = get_db()
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(Exception):
            db.execute(
                "INSERT INTO favoritos (cliente_id, profissional_id) VALUES (?, ?)",
                (987654321, 987654322),
            )
            db.commit()
        db.rollback()


def test_socket_read_receipt_requires_conversation_membership():
    reader_id, _, _ = make_user()
    partner_id, _, _ = make_user("profissional")
    outsider_id, _, _ = make_user()
    with app_module.app.app_context():
        db = get_db()
        conversation_id = db.execute(
            "INSERT INTO conversas (criado_em) VALUES (datetime('now')) RETURNING id"
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO conversa_participantes (conversa_id, usuario_id) VALUES (?, ?)",
            (conversation_id, reader_id),
        )
        db.execute(
            "INSERT INTO conversa_participantes (conversa_id, usuario_id) VALUES (?, ?)",
            (conversation_id, partner_id),
        )
        db.execute(
            "INSERT INTO conversa_mensagens (conversa_id, remetente_id, mensagem, lida) VALUES (?, ?, ?, 0)",
            (conversation_id, partner_id, "private"),
        )
        db.commit()

    def connect_as(user_id):
        http_client = app_module.app.test_client()
        set_session(http_client, user_id)
        return http_client, app_module.socketio.test_client(
            app_module.app, flask_test_client=http_client
        )

    _reader_http, reader_socket = connect_as(reader_id)
    _outsider_http, outsider_socket = connect_as(outsider_id)
    assert reader_socket.is_connected()
    assert outsider_socket.is_connected()

    outsider_socket.emit("mensagem_lida", {"conversation_id": conversation_id})
    with app_module.app.app_context():
        db = get_db()
        assert db.execute(
            "SELECT lida FROM conversa_mensagens WHERE conversa_id = ?",
            (conversation_id,),
        ).fetchone()["lida"] == 0

    reader_socket.emit("mensagem_lida", {"conversation_id": conversation_id})
    with app_module.app.app_context():
        db = get_db()
        assert db.execute(
            "SELECT lida FROM conversa_mensagens WHERE conversa_id = ?",
            (conversation_id,),
        ).fetchone()["lida"] == 1
    reader_socket.disconnect()
    outsider_socket.disconnect()


def test_unauthenticated_socket_is_rejected():
    with app_module.app.test_client() as http_client:
        socket_client = app_module.socketio.test_client(
            app_module.app, flask_test_client=http_client
        )
        assert not socket_client.is_connected()


def test_account_deletion_anonymizes_and_rolls_back_on_staging_failure(monkeypatch):
    upload_dir = Path(app_module.UPLOAD_FOLDER)
    names = [f"{uuid.uuid4().hex}.{ext}" for ext in ("pdf", "png", "jpg")]
    document_name, photo_name, logo_name = names
    email = f"delete-{uuid.uuid4().hex}@example.test"
    with app_module.app.app_context():
        db = get_db()
        user_id = db.execute(
            "INSERT INTO usuarios (nome, email, senha, telefone, tipo, approval_status, "
            "documento, foto_perfil, logo_empresa, deletion_requested) "
            "VALUES (?, ?, ?, ?, 'cliente', 'Ativo', ?, ?, ?, 1) RETURNING id",
            ("Private Person", email, "secret-hash", "5551234", document_name, photo_name, logo_name),
        ).fetchone()["id"]
        admin_id = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo, approval_status) "
            "VALUES (?, ?, ?, 'admin', 'Ativo') RETURNING id",
            ("Admin", f"admin-{uuid.uuid4().hex}@example.test", "hash"),
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO documentos_privados (usuario_id, tipo, nome_arquivo, mimetype, conteudo) "
            "VALUES (?, 'profissional', ?, 'application/pdf', ?)",
            (user_id, document_name, b"%PDF-test"),
        )
        db.commit()

    monkeypatch.setattr(app_module, "PRIVATE_UPLOAD_FOLDER", str(upload_dir))
    for name in names:
        (upload_dir / name).write_bytes(b"test-file")

    stale_client = app_module.app.test_client()
    set_session(stale_client, user_id)

    def process_as_admin():
        admin_client = app_module.app.test_client()
        set_session(admin_client, admin_id, csrf="delete-csrf")
        return admin_client.post(
            f"/admin/processar-exclusao/{user_id}",
            data={"_csrf_token": "delete-csrf"},
        )

    real_replace = os.replace
    rename_count = 0

    def fail_after_one_rename(source, destination):
        nonlocal rename_count
        rename_count += 1
        if rename_count == 2:
            raise OSError("simulated staging failure")
        return real_replace(source, destination)

    try:
        monkeypatch.setattr(app_module.os, "replace", fail_after_one_rename)
        failed = process_as_admin()
        assert failed.status_code == 302
        with app_module.app.app_context():
            db = get_db()
            unchanged = db.execute(
                "SELECT nome, email, deletion_requested, approval_status, auth_version "
                "FROM usuarios WHERE id = ?", (user_id,),
            ).fetchone()
            assert unchanged["nome"] == "Private Person"
            assert unchanged["email"] == email
            assert unchanged["deletion_requested"] == 1
            assert unchanged["approval_status"] == "Ativo"
            assert unchanged["auth_version"] == 0
        assert all((upload_dir / name).exists() for name in names)

        monkeypatch.setattr(app_module.os, "replace", real_replace)
        succeeded = process_as_admin()
        assert succeeded.status_code == 302
        with app_module.app.app_context():
            db = get_db()
            anonymized = db.execute(
                "SELECT nome, email, telefone, approval_status, auth_version, "
                "foto_perfil, logo_empresa FROM usuarios WHERE id = ?", (user_id,),
            ).fetchone()
            assert anonymized["nome"] == f"Conta removida {user_id}"
            assert anonymized["email"] == f"deleted-{user_id}@invalid.invalid"
            assert anonymized["telefone"] is None
            assert anonymized["approval_status"] == "Removado"
            assert anonymized["auth_version"] == 1
            assert anonymized["foto_perfil"] is None
            assert anonymized["logo_empresa"] is None
            assert db.execute(
                "SELECT 1 FROM documentos_privados WHERE usuario_id = ?", (user_id,)
            ).fetchone() is None
        assert not any((upload_dir / name).exists() for name in names)
        assert stale_client.get("/perfil").status_code == 302
    finally:
        monkeypatch.setattr(app_module.os, "replace", real_replace)
        for name in names:
            (upload_dir / name).unlink(missing_ok=True)
