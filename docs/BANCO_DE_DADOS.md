# Banco de dados

## Seleção do backend

`utils/db.py` resolve backend na inicialização e congela a URL em `app.config`. `development`, `dev`, `test` e `testing` são locais: padrão SQLite, mesmo quando existe `DATABASE_URL`, salvo seleção explícita `DATABASE_BACKEND=postgres`. `production`, `prod`, `staging` e qualquer ambiente não reconhecido são protegidos: exigem URL PostgreSQL válida e rejeitam SQLite. `FORCE_SQLITE` também não contorna ambiente protegido.

SQLite usa `database.db` na raiz do projeto. PostgreSQL usa `psycopg` e `dict_row`. Mensagens de conexão não devem expor credenciais. A aplicação traduz alguns comandos SQLite para PostgreSQL através de `_translate_sql`; ver `tests/test_sql_translation.py` e limitações em [limitações](LIMITACOES_E_PROBLEMAS.md).

## Criação e evolução do esquema

`init_db()` cria tabelas e indices, adiciona colunas ausentes e cria triggers que sincronizam flags de confirmacao. A rota profissional nao grava `Concluído` diretamente; a conclusao exige confirmacao dos participantes. Nao foi identificado mecanismo de migrations versionadas; a inicializacao pode modificar o banco no boot.

## Transações e conexão

Conexão única por contexto Flask (`g.db`), fechada em `teardown_appcontext`. Escritas fazem `commit()` explícito em diferentes rotas. SQLite/PostgreSQL não têm comportamento idêntico; verificar transações e concorrência em ambos os backends. O bootstrap de admin e criação de tabelas executam durante importação.

## Dados privados e retenção

`documentos_privados` guarda bytes no próprio banco, com tipo MIME e nome. A migração `scripts/migrate_existing_documents.py` copia documentos antigos, sem apagar origem (detalhes no guia legado de deploy). Backups precisam considerar o tamanho e sensibilidade desses BLOBs. Política de backup, retenção e restauração não está definida no código.

## Integridade e sessao (03/12/2026)

Conexoes SQLite ativam `PRAGMA foreign_keys=ON`. `usuarios.auth_version INTEGER NOT NULL DEFAULT 0` e `login_rate_limits` sao criados/atualizados pela inicializacao existente. Os limites de login usam chaves HMAC e janela de 15 minutos.

Operacoes check-then-write de servicos, propostas, avaliacoes e conversas usam `BEGIN IMMEDIATE` no SQLite e locks de tabela no PostgreSQL. SQLite concorrente passou; a sintaxe/comportamento PostgreSQL nao foi exercitada aqui. Nao foram adicionadas constraints que poderiam falhar diante de dados duplicados existentes.
