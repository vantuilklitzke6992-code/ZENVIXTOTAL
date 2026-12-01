import uuid
from io import BytesIO

import pytest
from werkzeug.datastructures import FileStorage
import app as app_module
from utils.db import get_db
from utils.uploads import inspect_upload

app = app_module.app


def test_documento_novo_so_e_servido_pela_rota_de_admin(tmp_path, monkeypatch):
    document = b"%PDF-1.7\nprivate test document"
    filename = f"{uuid.uuid4().hex}.pdf"
    email = f"upload-{uuid.uuid4().hex}@example.test"

    with app.app_context():
        db = get_db()
        cursor = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo, documento) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Teste Upload", email, "not-a-real-password", "profissional", filename),
        )
        user_id = cursor.lastrowid
        admin_email = f"admin-upload-{uuid.uuid4().hex}@example.test"
        admin_cursor = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo) "
            "VALUES (?, ?, ?, ?)",
            ("Admin Upload", admin_email, "not-a-real-password", "admin"),
        )
        admin_id = admin_cursor.lastrowid
        db.execute(
            "INSERT INTO documentos_privados "
            "(usuario_id, tipo, nome_arquivo, mimetype, conteudo) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, "profissional", filename, "application/pdf", document),
        )
        db.commit()

    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / filename).write_bytes(document)
    monkeypatch.setattr(app, "static_folder", str(tmp_path))

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = admin_id
            session["user_type"] = "admin"

        private_response = client.get(
            f"/admin/documento/{user_id}/profissional"
        )
        public_response = client.get(f"/static/uploads/{filename}")

    assert private_response.status_code == 200
    assert private_response.data == document
    assert private_response.headers["X-Content-Type-Options"] == "nosniff"
    assert public_response.status_code == 404


def test_upload_valida_assinatura_e_rejeita_extensao_falsa():
    valid_pdf = FileStorage(
        stream=BytesIO(b"%PDF-1.7\nconteudo"), filename="documento.pdf"
    )
    invalid_pdf = FileStorage(
        stream=BytesIO(b"nao e pdf"), filename="documento.pdf"
    )

    assert inspect_upload(valid_pdf, {"pdf"})[1:] == (
        "application/pdf",
        b"%PDF-1.7\nconteudo",
    )
    assert inspect_upload(invalid_pdf, {"pdf"}) is None


@pytest.mark.parametrize(
    ("route", "expected_status"),
    [
        ("/admin/recusar-usuario/{user_id}", "Recusado"),
        ("/admin/remover-usuario/{user_id}", "Removado"),
    ],
)
def test_recusa_ou_remocao_apaga_documentos_sem_apagar_usuario(
    route, expected_status, tmp_path, monkeypatch
):
    filename = f"{uuid.uuid4().hex}.pdf"
    email = f"cleanup-{uuid.uuid4().hex}@example.test"
    admin_email = f"admin-cleanup-{uuid.uuid4().hex}@example.test"
    private_folder = tmp_path / "private"
    public_folder = tmp_path / "public"
    private_folder.mkdir()
    public_folder.mkdir()
    (private_folder / filename).write_bytes(b"legacy private copy")
    (public_folder / filename).write_bytes(b"legacy public copy")
    monkeypatch.setattr(app_module, "PRIVATE_UPLOAD_FOLDER", str(private_folder))
    monkeypatch.setattr(app_module, "UPLOAD_FOLDER", str(public_folder))

    with app.app_context():
        db = get_db()
        user_id = db.execute(
            "INSERT INTO usuarios "
            "(nome, email, senha, tipo, documento, approval_status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("Conta preservada", email, "unused", "profissional", filename, "Pendente"),
        ).lastrowid
        admin_id = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo) VALUES (?, ?, ?, ?)",
            ("Admin cleanup", admin_email, "unused", "admin"),
        ).lastrowid
        db.execute(
            "INSERT INTO documentos_privados "
            "(usuario_id, tipo, nome_arquivo, mimetype, conteudo) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, "profissional", filename, "application/pdf", b"%PDF-data"),
        )
        db.commit()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = admin_id
            session["_csrf_token"] = "cleanup-token"
        response = client.post(
            route.format(user_id=user_id),
            data={"_csrf_token": "cleanup-token", "motivo": "Documento inválido"},
        )

    assert response.status_code == 302
    assert not (private_folder / filename).exists()
    assert not (public_folder / filename).exists()
    with app.app_context():
        db = get_db()
        retained_user = db.execute(
            "SELECT approval_status FROM usuarios WHERE id = ?", (user_id,)
        ).fetchone()
        assert retained_user["approval_status"] == expected_status
        assert db.execute(
            "SELECT 1 FROM documentos_privados WHERE usuario_id = ?", (user_id,)
        ).fetchone() is None


def test_processar_solicitacao_lgpd_apaga_documento_e_preserva_usuario(
    tmp_path, monkeypatch
):
    filename = f"{uuid.uuid4().hex}.pdf"
    email = f"deletion-{uuid.uuid4().hex}@example.test"
    admin_email = f"admin-deletion-{uuid.uuid4().hex}@example.test"
    legacy_folder = tmp_path / "legacy"
    legacy_folder.mkdir()
    (legacy_folder / filename).write_bytes(b"legacy document")
    monkeypatch.setattr(app_module, "UPLOAD_FOLDER", str(legacy_folder))
    monkeypatch.setattr(app_module, "PRIVATE_UPLOAD_FOLDER", str(tmp_path / "private"))

    with app.app_context():
        db = get_db()
        user_id = db.execute(
            "INSERT INTO usuarios "
            "(nome, email, senha, telefone, tipo, documento, deletion_requested) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            ("Pedido LGPD", email, "unused", "2799999999", "cliente", filename),
        ).lastrowid
        admin_id = db.execute(
            "INSERT INTO usuarios (nome, email, senha, tipo) VALUES (?, ?, ?, ?)",
            ("Admin LGPD", admin_email, "unused", "admin"),
        ).lastrowid
        db.execute(
            "INSERT INTO documentos_privados "
            "(usuario_id, tipo, nome_arquivo, mimetype, conteudo) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, "profissional", filename, "application/pdf", b"%PDF-data"),
        )
        db.commit()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = admin_id
            session["_csrf_token"] = "deletion-token"
        response = client.post(
            f"/admin/processar-exclusao/{user_id}",
            data={"_csrf_token": "deletion-token"},
        )

    assert response.status_code == 302
    assert not (legacy_folder / filename).exists()
    with app.app_context():
        db = get_db()
        retained_user = db.execute(
            "SELECT deletion_requested, approval_status, nome, email, telefone "
            "FROM usuarios WHERE id = ?",
            (user_id,),
        ).fetchone()
        assert retained_user["deletion_requested"] == 0
        assert retained_user["approval_status"] == "Removado"
        assert retained_user["nome"] == "Pedido LGPD"
        assert retained_user["email"] == email
        assert retained_user["telefone"] == "2799999999"
        assert db.execute(
            "SELECT 1 FROM documentos_privados WHERE usuario_id = ?", (user_id,)
        ).fetchone() is None
