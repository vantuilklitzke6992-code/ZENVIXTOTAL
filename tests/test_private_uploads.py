import uuid
from io import BytesIO

from werkzeug.datastructures import FileStorage
from app import app
from utils.db import get_db
from utils.uploads import inspect_upload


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
