"""Copy legacy uploads into the private database table without deleting files."""

import os
import sys

# Importing the application for this one-off copy must not run schema/bootstrap
# initialization. The target schema is a documented precondition for the script.
os.environ["ZENVIX_SKIP_STARTUP_INIT"] = "1"


PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app
from utils.db import get_db
from utils.uploads import UPLOAD_SIGNATURES


def migrate_existing_documents():
    copied = 0
    skipped = 0
    missing = []

    with app.app_context():
        db = get_db()
        source_folder = os.path.abspath(
            os.getenv("LEGACY_UPLOAD_FOLDER", app.config["UPLOAD_FOLDER"])
        )
        users = db.execute(
            "SELECT id, documento, documento_empresa FROM usuarios"
        ).fetchall()

        for user in users:
            for document_type, column in (
                ("profissional", "documento"),
                ("empresa", "documento_empresa"),
            ):
                stored_name = user[column]
                if not stored_name:
                    continue

                existing = db.execute(
                    "SELECT 1 FROM documentos_privados "
                    "WHERE usuario_id = ? AND tipo = ?",
                    (user["id"], document_type),
                ).fetchone()
                if existing:
                    skipped += 1
                    continue

                filename = os.path.basename(stored_name)
                if filename != stored_name:
                    missing.append((user["id"], document_type, stored_name))
                    continue

                source_path = os.path.join(source_folder, filename)
                if not os.path.isfile(source_path):
                    missing.append((user["id"], document_type, filename))
                    continue

                extension = filename.rsplit(".", 1)[-1].lower()
                signature_info = UPLOAD_SIGNATURES.get(extension)
                if not signature_info:
                    missing.append((user["id"], document_type, filename))
                    continue

                signature, mimetype = signature_info
                with open(source_path, "rb") as source_file:
                    content = source_file.read()
                if not content.startswith(signature):
                    missing.append((user["id"], document_type, filename))
                    continue

                db.execute(
                    "INSERT INTO documentos_privados "
                    "(usuario_id, tipo, nome_arquivo, mimetype, conteudo) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user["id"], document_type, filename, mimetype, content),
                )
                copied += 1

        db.commit()

    print(f"Copiados para o banco: {copied}")
    print(f"Já estavam no banco: {skipped}")
    print(f"Não encontrados ou inválidos: {len(missing)}")
    for user_id, document_type, filename in missing:
        print(f"  usuário {user_id} ({document_type}): {filename}")


if __name__ == "__main__":
    migrate_existing_documents()
