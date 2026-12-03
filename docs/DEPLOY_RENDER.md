# Deploy no Render

> **Aviso de auditoria:** este é um roteiro histórico preservado, não o procedimento atual verificado. O cabeçalho diz que publica `correcoes-seguranca`, mas `.github/workflows/deploy.yml` só constrói a imagem e chama o deploy hook quando o push é para `limpeza-tcc`; push em `correcoes-seguranca` executa apenas testes. Afirmações sobre plano gratuito e disco efêmero também dependem do serviço contratado e não foram verificadas. Use [DEPLOY.md](DEPLOY.md) para os requisitos confirmados pelo código e confira a configuração atual do Render antes de qualquer operação.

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

## 3. Baixar os documentos antigos

Antes do merge, entre no painel como admin e, para cada usuário que tenha documento, abra a rota correspondente: `/admin/documento/<id>/profissional` ou `/admin/documento/<id>/empresa`. Salve cada arquivo numa pasta local e use o caminho absoluto dessa pasta como `LEGACY_UPLOAD_FOLDER` ao rodar a migração.

No plano gratuito do Render, o disco é apagado a cada deploy. Por isso, baixe os documentos antigos para o computador local antes do merge, enquanto os arquivos ainda estão disponíveis. Se algum documento não for encontrado depois, será necessário pedir ao usuário que o envie novamente.

## 4. Ordem do merge e deploy

1. Confira o backup do banco e a disponibilidade dos uploads legados.
2. Teste login, cadastro e painel admin autenticado em ambiente local com `APP_ENV=development` antes do merge.
3. Revise e faça merge de `correcoes-seguranca` em `limpeza-tcc`. Esse merge dispara o deploy pelo GitHub Actions, que executa testes, constrói a imagem Docker e faz o deploy no Render.
4. Aguarde o deploy do Render e confirme nos logs que a aplicação iniciou com as variáveis de produção.
5. Rode a migração de documentos descrita abaixo contra o banco de produção e confira o relatório.
6. Valide login, cadastro, painel administrativo e acesso aos documentos migrados.
7. Só depois da validação e do backup confirmado, remova o fallback de arquivos legado em uma alteração posterior, conforme indicado no TODO do código.

## 5. Migre os documentos existentes

Rode o comando no computador local, com o `DATABASE_URL` de produção e as variáveis `APP_ENV`, `SECRET_KEY` e `SOCKET_ALLOWED_ORIGINS` definidas; o app exige as três ao iniciar. Faça um backup do banco antes de executar, pois o script grava diretamente no banco de produção. Defina `LEGACY_UPLOAD_FOLDER` para o caminho absoluto da pasta local onde salvou os documentos antigos:

```sh
LEGACY_UPLOAD_FOLDER=<CAMINHO_ABSOLUTO_DOS_UPLOADS_LEGADOS> python scripts/migrate_existing_documents.py
```

O script copia os documentos válidos para `documentos_privados` e não apaga os arquivos de origem. Confira as contagens de documentos copiados, já presentes e não encontrados ou inválidos. Resolva os itens reportados e rode novamente quando necessário; os documentos já migrados são ignorados. Mantenha os uploads antigos disponíveis até concluir as verificações.

## 6. Remova o fallback após a migração

Em `app.py`, localize o TODO `Remove this fallback after confirming the production migration is complete.` e remova o bloco que procura e serve arquivos em `PRIVATE_UPLOAD_FOLDER` e `UPLOAD_FOLDER` quando não encontra o documento no banco. Faça isso somente após confirmar que todos os documentos necessários estão em `documentos_privados`, que o acesso administrativo foi validado e que há backup restaurável. Remova o TODO junto com o fallback e publique essa limpeza em um novo merge/deploy; não a inclua antes da migração ser comprovada.

## Validacao do workflow (03/12/2026)

O workflow usa `curl --fail` para que HTTP 4xx/5xx falhe o job sem imprimir o corpo da resposta. Depois de acionar o webhook, testa `RENDER_HEALTHCHECK_URL` (variavel de Actions) por ate quatro minutos quando configurada. Sem essa variavel, o job confirma somente a aceitacao do webhook e registra que a saude da aplicacao nao foi verificada. Nenhum deploy foi executado nesta alteracao.
