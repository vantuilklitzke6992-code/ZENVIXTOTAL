# Configuração

`utils/app_init.py` carrega `.env` da raiz via python-dotenv antes de construir Flask. Variáveis devem ser definidas no ambiente de execução/secret manager; `.env` está ignorado pelo Git. Não publicar valores secretos.

| Variável | Uso | Regra observada |
|---|---|---|
| `APP_ENV` | Ambiente principal; fallback `FLASK_ENV`, depois development. | local: dev/development/test/testing; protegido: prod/production/staging e valores desconhecidos. |
| `FLASK_ENV` | Fallback de ambiente. | `APP_ENV` tem precedência. |
| `FLASK_DEBUG` | Debug. | Padrão ligado em development e desligado fora; valor `1` habilita. |
| `SECRET_KEY` | Assinatura da sessão Flask. | Obrigatória em production; fora disso, chave aleatória por processo se ausente. |
| `DATABASE_BACKEND` | Backend local explícito. | vazio/sqlite/postgres/postgresql. Em protegido, sqlite rejeitado. |
| `DATABASE_URL` | Conexão PostgreSQL. | Obrigatória e validada em ambiente protegido; nunca registrar credenciais. |
| `PORT` | Porta do servidor. | Inteiro, padrão 5000. |
| `SOCKET_ALLOWED_ORIGINS` | Origens CORS Socket.IO separadas por vírgula. | Obrigatória explícita sem `*` em production; padrão curinga fora. |
| `PRIVATE_UPLOAD_FOLDER` | Diretório privado/fallback de arquivo. | Padrão `instance/uploads_privados`; erro se estiver dentro de static. |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Bootstrap de admin. | Ambos ou nenhum; senha não vazia. |
| `LEGACY_UPLOAD_FOLDER` | Origem do script de migração. | Usada por `scripts/migrate_existing_documents.py`, não pelo fluxo normal. |

SQLite usa caminho fixo `database.db` na raiz calculada pelo módulo; não há variável de caminho do SQLite identificada. `MAX_CONTENT_LENGTH` é configuração fixa de 16 MiB.
