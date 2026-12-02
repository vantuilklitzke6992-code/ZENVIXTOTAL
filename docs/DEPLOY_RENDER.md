# Deploy no Render

Este roteiro publica a branch `correcoes-seguranca` no serviço web do Render e migra documentos legados. Substitua cada placeholder pelos dados reais do projeto; não salve segredos no repositório.

## 1. Faça e confira o backup

Antes de qualquer merge ou deploy, crie um snapshot/backup do banco de produção no provedor que o hospeda. Para PostgreSQL, também é possível exportar com `pg_dump`:

```sh
pg_dump "$DATABASE_URL" --format=custom --file=<ARQUIVO_DE_BACKUP>
```

Confirme que o arquivo de backup existe e que o procedimento de restauração está disponível. Preserve também os arquivos antigos de `static/uploads` até a migração ser verificada.

## 2. Defina as variáveis no Render

No serviço web, configure as variáveis de ambiente antes de iniciar a versão de produção:

```text
APP_ENV=production
SECRET_KEY=<SEGREDO_FORTE_E_ALEATORIO>
SOCKET_ALLOWED_ORIGINS=<ORIGEM_HTTPS_DO_SERVICO>[,<OUTRA_ORIGEM_HTTPS_AUTORIZADA>]
DATABASE_URL=<URL_DO_BANCO_DE_PRODUCAO>
```

Use a URL fornecida pelo banco de produção. `SOCKET_ALLOWED_ORIGINS` deve listar as origens exatas permitidas, separadas por vírgula; não use `*` em produção. Mantenha `SECRET_KEY` privada e estável entre reinícios e deploys.

## 3. Ordem do merge e deploy

1. Confira o backup do banco e a disponibilidade dos uploads legados.
2. Revise e faça merge de `correcoes-seguranca` na branch de produção definida pelo repositório.
3. Aguarde o deploy do Render e confirme nos logs que a aplicação iniciou com as variáveis de produção.
4. Rode a migração de documentos descrita abaixo contra o banco de produção e confira o relatório.
5. Valide login, cadastro, painel administrativo e acesso aos documentos migrados.
6. Só depois da validação e do backup confirmado, remova o fallback de arquivos legado em uma alteração posterior, conforme indicado no TODO do código.

## 4. Migre os documentos existentes

Execute o comando no ambiente do serviço, com o mesmo `DATABASE_URL` de produção e o diretório que contém os uploads antigos. Defina `LEGACY_UPLOAD_FOLDER` para o caminho absoluto real desse diretório:

```sh
LEGACY_UPLOAD_FOLDER=<CAMINHO_ABSOLUTO_DOS_UPLOADS_LEGADOS> python scripts/migrate_existing_documents.py
```

O script copia os documentos válidos para `documentos_privados` e não apaga os arquivos de origem. Confira as contagens de documentos copiados, já presentes e não encontrados ou inválidos. Resolva os itens reportados e rode novamente quando necessário; os documentos já migrados são ignorados. Mantenha os uploads antigos disponíveis até concluir as verificações.

## 5. Remova o fallback após a migração

Em `app.py`, localize o TODO `Remove this fallback after confirming the production migration is complete.` e remova o bloco que procura e serve arquivos em `PRIVATE_UPLOAD_FOLDER` e `UPLOAD_FOLDER` quando não encontra o documento no banco. Faça isso somente após confirmar que todos os documentos necessários estão em `documentos_privados`, que o acesso administrativo foi validado e que há backup restaurável. Remova o TODO junto com o fallback e publique essa limpeza em um novo merge/deploy; não a inclua antes da migração ser comprovada.
