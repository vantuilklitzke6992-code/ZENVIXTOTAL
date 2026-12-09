import ipaddress
import os
import re
import sqlite3
from typing import Any, cast
from urllib.parse import urlsplit
from flask import current_app, g, has_app_context
from werkzeug.security import generate_password_hash
from utils.environment import get_app_env as _get_normalized_app_env

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))

DATABASE_PATH = os.path.join(BASE_DIR, "database.db")
FORCE_SQLITE = False

LOCAL_APP_ENVS = {"development", "test"}


def get_app_env():
    """Return a normalized environment name for database selection."""
    return _get_normalized_app_env()


def _valid_postgres_url(database_url):
    if not database_url:
        return False
    try:
        parsed = urlsplit(database_url)
        if (
            parsed.scheme not in {"postgres", "postgresql"}
            or not parsed.netloc
            or not parsed.path.startswith("/")
            or not parsed.path[1:]
            or parsed.path[1:] == "/"
            or parsed.fragment
        ):
            return False

        hostname = parsed.hostname
        if not hostname or any(char.isspace() for char in hostname):
            return False
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            try:
                ascii_hostname = hostname.encode("idna").decode("ascii")
            except UnicodeError:
                return False
            normalized_hostname = ascii_hostname.rstrip(".")
            labels = normalized_hostname.split(".")
            if (
                not normalized_hostname
                or len(normalized_hostname) > 253
                or any(
                    not label
                    or len(label) > 63
                    or re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
                    is None
                    for label in labels
                )
                or (
                    len(labels) == 4
                    and all(label.isdigit() for label in labels)
                )
            ):
                return False

        authority = parsed.netloc.rsplit("@", 1)[-1]
        if authority.startswith("["):
            closing_bracket = authority.find("]")
            if closing_bracket < 0:
                return False
            port_suffix = authority[closing_bracket + 1 :]
            if port_suffix and not port_suffix.startswith(":"):
                return False
            if port_suffix == ":":
                return False
        elif ":" in authority:
            if authority.count(":") != 1 or authority.endswith(":"):
                return False
            if not authority.rsplit(":", 1)[1].isdigit():
                return False

        port = parsed.port
        return port is None or 1 <= port <= 65535
    except (TypeError, ValueError):
        return False


def _resolve_database_settings():
    app_env = get_app_env()
    database_url = os.getenv("DATABASE_URL", "").strip()
    backend = os.getenv("DATABASE_BACKEND", "").strip().lower()

    if backend not in {"", "sqlite", "postgres", "postgresql"}:
        raise RuntimeError("DATABASE_BACKEND deve ser sqlite ou postgres.")

    is_local = app_env in LOCAL_APP_ENVS
    is_protected = not is_local

    if is_protected:
        if backend == "sqlite" or FORCE_SQLITE:
            raise RuntimeError(
                "SQLite nao pode ser utilizado em ambiente protegido."
            )
        if not _valid_postgres_url(database_url):
            raise RuntimeError(
                "Configuracao de PostgreSQL ausente ou invalida "
                "no ambiente protegido."
            )
        return "postgres", database_url

    if FORCE_SQLITE or backend == "sqlite":
        return "sqlite", None

    if backend in {"postgres", "postgresql"}:
        if not _valid_postgres_url(database_url):
            raise RuntimeError(
                "DATABASE_URL deve apontar para um PostgreSQL valido."
            )
        return "postgres", database_url
    return "sqlite", None


def resolve_database_config():
    """Resolve the database backend without exposing or storing credentials."""
    backend, _ = _resolve_database_settings()
    return backend


def validate_database_config():
    """Return the validated backend and URL for the Flask app configuration."""
    return _resolve_database_settings()


def using_postgres():
    """Return the backend fixed for the current Flask application."""
    if has_app_context():
        resolved_backend = current_app.config.get("DATABASE_BACKEND_RESOLVED")
        if resolved_backend in {"sqlite", "postgres"}:
            return resolved_backend == "postgres"
    return resolve_database_config() == "postgres"


def integrity_error_types():
    """Return integrity exception types for the active database driver."""
    if using_postgres():
        import psycopg
        return (psycopg.IntegrityError,)
    return (sqlite3.IntegrityError,)


def _translate_sql_code(sql):
    """Translate syntax in a SQL code fragment with no quoted regions."""
    sql = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)
    sql = re.sub(
        r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
        "BIGSERIAL PRIMARY KEY",
        sql,
        flags=re.I,
    )
    # SQLite LIKE is case-insensitive for ordinary ASCII text by default.
    sql = re.sub(r"\bLIKE\b", "ILIKE", sql, flags=re.I)
    # Application queries use question marks as parameter placeholders.
    sql = sql.replace("?", "%s")
    return sql


def _translate_sql(sql):
    """Translate SQLite SQL syntax without rewriting quoted or commented text."""
    translated = []
    code_start = 0
    index = 0

    recent_access_pattern = re.compile(
        r"(?<![\w.])(?P<qualifier>[A-Za-z_]\w*\s*\.\s*)?"
        r"ultimo_acesso\s*(<=|>=|<|>)\s*datetime\(\s*['\"]now['\"]\s*,\s*['\"]-5 minutes['\"]\s*\)",
        flags=re.I,
    )
    datetime_pattern = re.compile(
        r"datetime\(\s*['\"]now['\"]\s*(?:,\s*['\"]-5 minutes['\"]\s*)?\)",
        flags=re.I,
    )

    while index < len(sql):
        # Recognize date expressions only in SQL code. Their quoted arguments
        # are part of this known expression, not arbitrary string contents.
        match = recent_access_pattern.match(sql, index)
        if match:
            translated.append(_translate_sql_code(sql[code_start:index]))
            translated.append(
                f"CAST({match.group('qualifier') or ''}ultimo_acesso AS TIMESTAMP) "
                f"{match.group(2)} "
                "(CURRENT_TIMESTAMP - INTERVAL '5 minutes')"
            )
            index = match.end()
            code_start = index
            continue

        match = datetime_pattern.match(sql, index)
        if match:
            translated.append(_translate_sql_code(sql[code_start:index]))
            if "," in match.group(0):
                translated.append("(CURRENT_TIMESTAMP - INTERVAL '5 minutes')")
            else:
                translated.append("CURRENT_TIMESTAMP")
            index = match.end()
            code_start = index
            continue

        char = sql[index]
        protected_end = None

        if char == "'":
            escaped_string = (
                index > 0
                and sql[index - 1] in "eE"
                and (index < 2 or not (sql[index - 2].isalnum() or sql[index - 2] == "_"))
            )
            cursor = index + 1
            while cursor < len(sql):
                if escaped_string and sql[cursor] == "\\":
                    cursor += 2
                elif sql[cursor] == "'":
                    if cursor + 1 < len(sql) and sql[cursor + 1] == "'":
                        cursor += 2
                    else:
                        cursor += 1
                        break
                else:
                    cursor += 1
            protected_end = min(cursor, len(sql))

        elif char == '"':
            cursor = index + 1
            while cursor < len(sql):
                if sql[cursor] == '"':
                    if cursor + 1 < len(sql) and sql[cursor + 1] == '"':
                        cursor += 2
                    else:
                        cursor += 1
                        break
                else:
                    cursor += 1
            protected_end = min(cursor, len(sql))

        elif sql.startswith("--", index):
            cursor = index + 2
            while cursor < len(sql) and sql[cursor] not in "\r\n":
                cursor += 1
            protected_end = cursor

        elif sql.startswith("/*", index):
            cursor = index + 2
            depth = 1
            while cursor < len(sql) and depth:
                if sql.startswith("/*", cursor):
                    depth += 1
                    cursor += 2
                elif sql.startswith("*/", cursor):
                    depth -= 1
                    cursor += 2
                else:
                    cursor += 1
            protected_end = cursor

        elif char == "$":
            delimiter_end = sql.find("$", index + 1)
            if delimiter_end != -1:
                tag = sql[index + 1:delimiter_end]
                valid_tag = not tag or (
                    (tag[0].isalpha() or tag[0] == "_")
                    and all(character.isalnum() or character == "_" for character in tag[1:])
                )
                if valid_tag:
                    delimiter = sql[index:delimiter_end + 1]
                    closing = sql.find(delimiter, delimiter_end + 1)
                    protected_end = len(sql) if closing == -1 else closing + len(delimiter)

        if protected_end is None:
            index += 1
            continue

        translated.append(_translate_sql_code(sql[code_start:index]))
        translated.append(sql[index:protected_end])
        index = protected_end
        code_start = index

    translated.append(_translate_sql_code(sql[code_start:]))
    sql = "".join(translated)
    if re.match(r"\s*INSERT\s+INTO\s+categorias\s*\(", sql, flags=re.I):
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return sql


class _PostgresConnection:
    """Small compatibility layer for the SQLite-style db API used by the app."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, params=None):
        sql = _translate_sql(sql)
        if params is None:
            return self._connection.execute(sql)
        return self._connection.execute(sql, params)

    def executemany(self, sql, seq_of_params):
        sql = _translate_sql(sql)
        with self._connection.cursor() as cursor:
            cursor.executemany(sql, seq_of_params)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def get_db():
    if "db" not in g:
        if using_postgres():
            import psycopg
            from psycopg.rows import dict_row

            # Cast only the callable for Pylance; runtime behavior is unchanged.
            connect = cast(Any, psycopg.connect)
            try:
                connection = connect(
                    current_app.config["DATABASE_URL_RESOLVED"],
                    row_factory=dict_row,
                )
            except Exception:
                raise RuntimeError(
                    "Falha ao conectar ao PostgreSQL configurado."
                ) from None
            g.db = _PostgresConnection(connection)
        else:
            g.db = sqlite3.connect(DATABASE_PATH)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")

    return g.db


def begin_serialized_write(table):
    """Serialize check-then-write invariants across threads/processes."""
    allowed_tables = {
        "servicos", "servico_propostas_valor", "avaliacoes", "conversas",
    }
    if table not in allowed_tables:
        raise ValueError("Tabela nao permitida para escrita serializada.")
    db = get_db()
    if using_postgres():
        db.execute(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE")
    elif not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def add_column_if_missing(table, column_name, column_type_def):
    db = get_db()
    if using_postgres():
        columns = [
            row["column_name"]
            for row in db.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = %s",
                (table,),
            ).fetchall()
        ]
    else:
        columns = [
            row["name"]
            for row in db.execute(f"PRAGMA table_info({table})").fetchall()
        ]

    if column_name not in columns:
        db.execute(
            f"ALTER TABLE {table} ADD COLUMN {column_name} {column_type_def}"
        )


def normalize_usuarios_schema():
    db = get_db()
    rows = db.execute("PRAGMA table_info(usuarios)").fetchall()
    existing_columns = [row["name"] for row in rows]

    expected_columns = [
        "id",
        "nome",
        "email",
        "senha",
        "telefone",
        "cidade",
        "tipo",
        "bio",
        "especialidade",
        "empresa_nome",
        "estado",
        "bairro",
        "cpf",
        "documento",
        "foto_perfil",
        "cnpj",
        "documento_empresa",
        "logo_empresa",
        "approval_status",
        "auth_version",
        "deletion_requested",
        "rejection_reason",
        "status_online",
        "ultimo_acesso",
    ]

    invalid_columns = [
        col
        for col in existing_columns
        if col and col not in expected_columns
    ]

    if not invalid_columns:
        return

    valid_columns = [
        col
        for col in expected_columns
        if col in existing_columns
    ]

    columns_to_copy = ", ".join(valid_columns)

    db.execute("ALTER TABLE usuarios RENAME TO usuarios_old")

    db.execute("""
        CREATE TABLE usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            senha TEXT NOT NULL,
            telefone TEXT,
            cidade TEXT,
            tipo TEXT NOT NULL,
            bio TEXT,
            especialidade TEXT,
            empresa_nome TEXT,
            estado TEXT,
            bairro TEXT,
            cpf TEXT,
            documento TEXT,
            foto_perfil TEXT,
            cnpj TEXT,
            documento_empresa TEXT,
            logo_empresa TEXT,
            approval_status TEXT,
            auth_version INTEGER NOT NULL DEFAULT 0,
            deletion_requested INTEGER DEFAULT 0,
            rejection_reason TEXT,
            status_online TEXT DEFAULT 'offline',
            ultimo_acesso TEXT
        )
    """)

    if columns_to_copy:
        db.execute(
            f"""
            INSERT INTO usuarios ({columns_to_copy})
            SELECT {columns_to_copy}
            FROM usuarios_old
            """
        )

    db.execute("DROP TABLE usuarios_old")


def repair_usuarios_foreign_keys():
    db = get_db()

    tables = db.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type = 'table' AND sql IS NOT NULL AND sql LIKE '%usuarios_old%'"
    ).fetchall()

    if not tables:
        return

    foreign_keys_enabled = db.execute(
        "PRAGMA foreign_keys"
    ).fetchone()[0]

    legacy_alter_table = db.execute(
        "PRAGMA legacy_alter_table"
    ).fetchone()[0]

    db.commit()

    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("PRAGMA legacy_alter_table = ON")

    try:
        db.execute("BEGIN")

        for table in tables:
            table_name = table["name"]
            temporary_name = f"__fk_repair_{table_name}"

            table_sql = re.sub(
                r"usuarios_old",
                "usuarios",
                table["sql"],
                flags=re.IGNORECASE,
            )

            objects = db.execute(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE tbl_name = ? AND type IN ('index', 'trigger') "
                "AND sql IS NOT NULL",
                (table_name,),
            ).fetchall()

            columns = [
                row["name"]
                for row in db.execute(
                    f'PRAGMA table_info("{table_name}")'
                )
            ]

            quoted_columns = ", ".join(
                f'"{column}"'
                for column in columns
            )

            for obj in objects:
                db.execute(
                    f'DROP {obj["type"].upper()} "{obj["name"]}"'
                )

            db.execute(
                f'ALTER TABLE "{table_name}" '
                f'RENAME TO "{temporary_name}"'
            )

            db.execute(table_sql)

            db.execute(
                f'INSERT INTO "{table_name}" ({quoted_columns}) '
                f'SELECT {quoted_columns} FROM "{temporary_name}"'
            )

            db.execute(
                f'DROP TABLE "{temporary_name}"'
            )

            for obj in objects:
                db.execute(
                    re.sub(
                        rf"(?i)\b{re.escape(temporary_name)}\b",
                        table_name,
                        obj["sql"],
                    )
                )

        db.commit()

    except Exception:
        db.rollback()
        raise

    finally:
        db.execute(
            f"PRAGMA legacy_alter_table = {legacy_alter_table}"
        )

        db.execute(
            f"PRAGMA foreign_keys = {foreign_keys_enabled}"
        )


def ensure_admin_user():
    db = get_db()

    admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD")

    # Admin bootstrap is opt-in and requires both configured credentials.
    if not admin_email and not admin_password:
        return

    if not admin_email or not admin_password or not admin_password.strip():
        raise RuntimeError(
            "ADMIN_EMAIL e ADMIN_PASSWORD devem ser configurados juntos."
        )

    existing_email = db.execute(
        "SELECT id, tipo FROM usuarios WHERE lower(email) = ?",
        (admin_email,),
    ).fetchone()

    if existing_email:
        if existing_email["tipo"] != "admin":
            raise RuntimeError(
                "ADMIN_EMAIL ja pertence a uma conta que nao e administradora."
            )
        return

    existing_admin = db.execute(
        "SELECT id, email FROM usuarios WHERE tipo = 'admin' LIMIT 1"
    ).fetchone()

    if existing_admin:
        raise RuntimeError(
            "Ja existe um administrador com outro email; nenhum novo administrador foi criado."
        )

    senha_segura = generate_password_hash(admin_password)
    db.execute(
        """
        INSERT INTO usuarios (
            nome,
            email,
            senha,
            tipo,
            approval_status
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            "Administrador",
            admin_email,
            senha_segura,
            "admin",
            "Ativo",
        ),
    )
    db.commit()


def init_db():
    db = get_db()

    db.execute("""
        CREATE TABLE IF NOT EXISTS login_rate_limits (
            key_hash TEXT PRIMARY KEY,
            window_started BIGINT NOT NULL,
            attempts INTEGER NOT NULL
        )
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_login_rate_limits_window "
        "ON login_rate_limits(window_started)"
    )


    db.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            senha TEXT NOT NULL,
            telefone TEXT,
            cidade TEXT,
            tipo TEXT NOT NULL,
            bio TEXT,
            especialidade TEXT,
            empresa_nome TEXT,
            estado TEXT,
            bairro TEXT,
            cpf TEXT,
            documento TEXT,
            foto_perfil TEXT,
            cnpj TEXT,
            documento_empresa TEXT,
            logo_empresa TEXT,
            approval_status TEXT
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS external_identities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            provider TEXT NOT NULL,
            issuer TEXT NOT NULL,
            subject TEXT NOT NULL,
            created_at BIGINT NOT NULL,
            last_used_at BIGINT,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE,
            UNIQUE (issuer, subject)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS oidc_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            purpose TEXT NOT NULL,
            usuario_id INTEGER,
            provider TEXT NOT NULL,
            state_hash TEXT NOT NULL UNIQUE,
            nonce_hash TEXT NOT NULL,
            nonce_ciphertext TEXT NOT NULL,
            code_verifier_ciphertext TEXT NOT NULL,
            browser_binding_hash TEXT NOT NULL,
            auth_version INTEGER,
            redirect_key TEXT NOT NULL,
            created_at BIGINT NOT NULL,
            expires_at BIGINT NOT NULL,
            consumed_at BIGINT,
            confirmation_expires_at BIGINT,
            confirmation_consumed_at BIGINT,
            candidate_issuer_ciphertext TEXT,
            candidate_subject_ciphertext TEXT,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
        )
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_external_identities_usuario "
        "ON external_identities(usuario_id, provider)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_oidc_transactions_expiry "
        "ON oidc_transactions(expires_at)"
    )

    document_blob_type = "BYTEA" if using_postgres() else "BLOB"
    db.execute(f"""
        CREATE TABLE IF NOT EXISTS documentos_privados (
            usuario_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            nome_arquivo TEXT NOT NULL,
            mimetype TEXT NOT NULL,
            conteudo {document_blob_type} NOT NULL,
            PRIMARY KEY (usuario_id, tipo),
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS servicos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER,
            profissional_id INTEGER,
            categoria TEXT,
            descricao TEXT,
            status TEXT,
            valor REAL,
            data_solicitacao TEXT,
            FOREIGN KEY(cliente_id) REFERENCES usuarios(id),
            FOREIGN KEY(profissional_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS avaliacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER,
            profissional_id INTEGER,
            nota INTEGER,
            comentario TEXT,
            servico_id INTEGER,
            FOREIGN KEY(cliente_id) REFERENCES usuarios(id),
            FOREIGN KEY(profissional_id) REFERENCES usuarios(id),
            FOREIGN KEY(servico_id) REFERENCES servicos(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS favoritos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cliente_id INTEGER,
            profissional_id INTEGER,
            FOREIGN KEY(cliente_id) REFERENCES usuarios(id),
            FOREIGN KEY(profissional_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS mensagens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            servico_id INTEGER,
            remetente_id INTEGER,
            mensagem TEXT,
            criado_em TEXT,
            FOREIGN KEY(servico_id) REFERENCES servicos(id),
            FOREIGN KEY(remetente_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS servico_propostas_valor (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            servico_id INTEGER NOT NULL,
            valor_anterior REAL NOT NULL,
            valor_proposto REAL NOT NULL,
            proponente_id INTEGER NOT NULL,
            estado TEXT DEFAULT 'Pendente',
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            respondido_em TEXT,
            FOREIGN KEY(servico_id) REFERENCES servicos(id),
            FOREIGN KEY(proponente_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS disponibilidade (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profissional_id INTEGER,
            dia_semana TEXT,
            horario_inicio TEXT,
            horario_fim TEXT,
            FOREIGN KEY(profissional_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS servicos_empresa (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER,
            titulo TEXT,
            descricao TEXT,
            valor REAL,
            FOREIGN KEY(empresa_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS conversas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS conversa_participantes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversa_id INTEGER,
            usuario_id INTEGER,
            FOREIGN KEY(conversa_id) REFERENCES conversas(id),
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS conversa_mensagens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversa_id INTEGER,
            remetente_id INTEGER,
            mensagem TEXT,
            criado_em TEXT,
            lida INTEGER DEFAULT 0,
            FOREIGN KEY(conversa_id) REFERENCES conversas(id),
            FOREIGN KEY(remetente_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS categorias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT UNIQUE
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS usuario_categorias (
            usuario_id BIGINT NOT NULL,
            categoria_id BIGINT NOT NULL,
            PRIMARY KEY (usuario_id, categoria_id),
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE,
            FOREIGN KEY (categoria_id) REFERENCES categorias(id) ON DELETE CASCADE
        )
    """)

    default_categories = [
        "Alvenaria e construção",
        "Instalações elétricas",
        "Instalações hidráulicas",
        "Pintura",
        "Acabamentos e revestimentos",
        "Reformas e ampliações",
        "Eletricista",
        "Encanador",
        "Faxineiro",
        "Pintor",
        "Pedreiro",
        "Técnico de Informática",
        "Mecânico",
        "Jardineiro",
        "Fotógrafo",
        "Profissional de Limpeza",
        "Outro",
    ]

    db.executemany(
        "INSERT OR IGNORE INTO categorias (nome) VALUES (?)",
        [(category,) for category in default_categories],
    )

    db.execute("""
        CREATE TABLE IF NOT EXISTS bloqueios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bloqueador_id INTEGER NOT NULL,
            bloqueado_id INTEGER NOT NULL,
            motivo TEXT,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            removido_em TEXT,
            ativo INTEGER DEFAULT 1,
            FOREIGN KEY(bloqueador_id) REFERENCES usuarios(id),
            FOREIGN KEY(bloqueado_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS denuncias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            denunciante_id INTEGER NOT NULL,
            denunciado_id INTEGER,
            servico_id INTEGER,
            conversa_id INTEGER,
            descricao TEXT NOT NULL,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'Aberta',
            dados_investigacao TEXT,
            FOREIGN KEY(denunciante_id) REFERENCES usuarios(id),
            FOREIGN KEY(denunciado_id) REFERENCES usuarios(id),
            FOREIGN KEY(servico_id) REFERENCES servicos(id),
            FOREIGN KEY(conversa_id) REFERENCES conversas(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS mensagem_historico (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tabela_origem TEXT NOT NULL,
            mensagem_id INTEGER NOT NULL,
            mensagem_original TEXT,
            mensagem_anterior TEXT,
            alterado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            usuario_id INTEGER,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS convites_empresa_profissional (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            profissional_id INTEGER NOT NULL,
            estado TEXT DEFAULT 'Pendente',
            mensagem TEXT,
            criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            atualizado_em TEXT,
            resposta_em TEXT,
            historico TEXT,
            FOREIGN KEY(empresa_id) REFERENCES usuarios(id),
            FOREIGN KEY(profissional_id) REFERENCES usuarios(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS vinculos_empresa_profissional (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            empresa_id INTEGER NOT NULL,
            profissional_id INTEGER NOT NULL,
            iniciado_em TEXT DEFAULT CURRENT_TIMESTAMP,
            encerrado_em TEXT,
            status TEXT DEFAULT 'Ativo',
            observacao TEXT,
            FOREIGN KEY(empresa_id) REFERENCES usuarios(id),
            FOREIGN KEY(profissional_id) REFERENCES usuarios(id)
        )
    """)

    if not using_postgres():
        normalize_usuarios_schema()
        repair_usuarios_foreign_keys()

    add_column_if_missing("usuarios", "bio", "TEXT")
    add_column_if_missing("usuarios", "especialidade", "TEXT")
    add_column_if_missing("usuarios", "empresa_nome", "TEXT")
    add_column_if_missing("usuarios", "estado", "TEXT")
    add_column_if_missing("usuarios", "bairro", "TEXT")
    add_column_if_missing("usuarios", "cpf", "TEXT")
    add_column_if_missing("usuarios", "documento", "TEXT")
    add_column_if_missing("usuarios", "foto_perfil", "TEXT")
    add_column_if_missing("usuarios", "cnpj", "TEXT")
    add_column_if_missing("usuarios", "documento_empresa", "TEXT")
    add_column_if_missing("usuarios", "logo_empresa", "TEXT")
    add_column_if_missing("usuarios", "approval_status", "TEXT")
    add_column_if_missing(
        "usuarios", "auth_version", "INTEGER NOT NULL DEFAULT 0"
    )

    add_column_if_missing(
        "usuarios",
        "status_online",
        "TEXT DEFAULT 'offline'",
    )

    add_column_if_missing("usuarios", "ultimo_acesso", "TEXT")

    add_column_if_missing(
        "usuarios",
        "deletion_requested",
        "INTEGER DEFAULT 0",
    )

    add_column_if_missing(
        "usuarios",
        "rejection_reason",
        "TEXT",
    )

    add_column_if_missing("servicos", "status", "TEXT")
    add_column_if_missing("servicos", "valor", "REAL")

    add_column_if_missing(
        "servicos",
        "data_solicitacao",
        "TEXT",
    )

    add_column_if_missing(
        "servicos",
        "motivo_cancelamento",
        "TEXT",
    )

    add_column_if_missing(
        "servicos",
        "cliente_confirmou_conclusao",
        "INTEGER DEFAULT 0",
    )

    add_column_if_missing(
        "servicos",
        "profissional_confirmou_conclusao",
        "INTEGER DEFAULT 0",
    )

    add_column_if_missing(
        "servicos",
        "data_cancelamento",
        "TEXT",
    )

    add_column_if_missing(
        "servicos",
        "data_conclusao",
        "TEXT",
    )

    add_column_if_missing(
        "servicos",
        "valor_historico",
        "TEXT",
    )

    add_column_if_missing(
        "avaliacoes",
        "servico_id",
        "INTEGER",
    )

    add_column_if_missing(
        "avaliacoes",
        "criado_em",
        "TEXT",
    )

    add_column_if_missing(
        "avaliacoes",
        "editado_em",
        "TEXT",
    )

    add_column_if_missing(
        "avaliacoes",
        "edicoes",
        "INTEGER DEFAULT 0",
    )

    add_column_if_missing(
        "avaliacoes",
        "resposta_publica",
        "TEXT",
    )

    add_column_if_missing(
        "mensagens",
        "apagado",
        "INTEGER DEFAULT 0",
    )

    add_column_if_missing(
        "mensagens",
        "apagado_em",
        "TEXT",
    )

    add_column_if_missing(
        "mensagens",
        "editado_em",
        "TEXT",
    )

    add_column_if_missing(
        "conversa_mensagens",
        "apagado",
        "INTEGER DEFAULT 0",
    )

    add_column_if_missing(
        "conversa_mensagens",
        "apagado_em",
        "TEXT",
    )

    add_column_if_missing(
        "conversa_mensagens",
        "editado_em",
        "TEXT",
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_bloqueios_bloqueador "
        "ON bloqueios(bloqueador_id)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_bloqueios_bloqueado "
        "ON bloqueios(bloqueado_id)"
    )

    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "idx_bloqueios_ativo_unique "
        "ON bloqueios(bloqueador_id, bloqueado_id) "
        "WHERE ativo = 1"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_denuncias_status "
        "ON denuncias(status)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_denuncias_servico "
        "ON denuncias(servico_id)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_denuncias_conversa "
        "ON denuncias(conversa_id)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_mensagem_historico_mensagem "
        "ON mensagem_historico(tabela_origem, mensagem_id)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_convites_empresa_profissional_estado "
        "ON convites_empresa_profissional(empresa_id, profissional_id, estado)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_vinculos_empresa_profissional_status "
        "ON vinculos_empresa_profissional(empresa_id, profissional_id, status)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_servico_propostas_valor_servico "
        "ON servico_propostas_valor(servico_id, estado)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_avaliacoes_profissional "
        "ON avaliacoes(profissional_id)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_servicos_profissional_status "
        "ON servicos(profissional_id, status)"
    )

    db.execute(
        "CREATE INDEX IF NOT EXISTS "
        "idx_disponibilidade_profissional "
        "ON disponibilidade(profissional_id)"
    )

    if using_postgres():
        db.execute("""
            CREATE OR REPLACE FUNCTION sync_servicos_status_after_confirmation()
            RETURNS TRIGGER AS $$
            BEGIN
                UPDATE servicos
                SET status = CASE
                    WHEN NEW.status = 'Cancelado' THEN 'Cancelado'
                    WHEN NEW.status = 'Concluído' THEN 'Concluído'
                    WHEN NEW.cliente_confirmou_conclusao = 1
                     AND NEW.profissional_confirmou_conclusao = 1
                        THEN 'Concluído'
                    WHEN NEW.cliente_confirmou_conclusao = 1
                      OR NEW.profissional_confirmou_conclusao = 1
                        THEN 'Aguardando confirmação'
                    ELSE NEW.status
                END,
                data_conclusao = CASE
                    WHEN NEW.cliente_confirmou_conclusao = 1
                     AND NEW.profissional_confirmou_conclusao = 1
                        THEN CURRENT_TIMESTAMP
                    ELSE NULL
                END
                WHERE id = NEW.id;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
        """)
        db.execute("DROP TRIGGER IF EXISTS trg_servicos_sync_status_after_confirmation_update ON servicos")
        db.execute("""
            CREATE TRIGGER trg_servicos_sync_status_after_confirmation_update
            AFTER UPDATE OF cliente_confirmou_conclusao, profissional_confirmou_conclusao
            ON servicos
            FOR EACH ROW
            WHEN (
                NEW.cliente_confirmou_conclusao IS DISTINCT FROM OLD.cliente_confirmou_conclusao
                OR NEW.profissional_confirmou_conclusao IS DISTINCT FROM OLD.profissional_confirmou_conclusao
            )
            EXECUTE FUNCTION sync_servicos_status_after_confirmation()
        """)
    else:
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_servicos_sync_status_after_confirmation_update
            AFTER UPDATE OF cliente_confirmou_conclusao, profissional_confirmou_conclusao
            ON servicos
            WHEN NEW.cliente_confirmou_conclusao <> OLD.cliente_confirmou_conclusao
              OR NEW.profissional_confirmou_conclusao <> OLD.profissional_confirmou_conclusao
            BEGIN
                UPDATE servicos
                SET status = CASE
                    WHEN NEW.status = 'Cancelado' THEN 'Cancelado'
                    WHEN NEW.status = 'Concluído' THEN 'Concluído'
                    WHEN NEW.cliente_confirmou_conclusao = 1
                     AND NEW.profissional_confirmou_conclusao = 1
                        THEN 'Concluído'
                    WHEN NEW.cliente_confirmou_conclusao = 1
                      OR NEW.profissional_confirmou_conclusao = 1
                        THEN 'Aguardando confirmação'
                    ELSE NEW.status
                END,
                data_conclusao = CASE
                    WHEN NEW.cliente_confirmou_conclusao = 1
                     AND NEW.profissional_confirmou_conclusao = 1
                        THEN datetime('now')
                    ELSE NULL
                END
                WHERE id = NEW.id;
            END;
        """)
    db.commit()
