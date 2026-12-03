# Arquivos e uploads

## Categorias e validação

`routes/auth.py` aceita comprovantes PDF/JPG/PNG e imagens JPG/PNG. `utils/uploads.py` verifica extensão permitida e assinatura inicial; nome é UUID. A aplicação limita o corpo HTTP a 16 MiB em `utils/app_init.py`. Isso não é validação completa de conteúdo nem escaneamento antivírus.

## Destino

- Documentos novos de profissional/empresa são gravados como bytes em `documentos_privados` no banco, com nome, MIME e tipo. `PRIVATE_UPLOAD_FOLDER` é uma pasta configurável usada pelo fallback de arquivos legados; o fluxo atual de cadastro não grava comprovantes novos nela. A aplicação falha se o caminho configurado estiver dentro de `static/`.
- Fotos de perfil e logos ficam em `static/uploads` e suas referências em `usuarios`; são arquivos potencialmente públicos através do servidor estático.
- Existe script `scripts/migrate_existing_documents.py` para importar arquivos antigos ao banco.

## Acesso e remoção

`/admin/documento/<user_id>/<document_type>` é a rota observada para servir comprovantes privados após checagem administrativa. Há fallback legado no `app.py` que procura arquivo no disco quando BLOB não existe; sua existência aumenta dependência da persistência de disco e requer remoção apenas após reconciliação operacional documentada. Rotas de moderação/exclusão chamam helpers de limpeza.

## Operação e riscos

Persistência do filesystem em hospedagem efêmera não está garantida pelo código. Documentos em BLOB aumentam backup do banco e exigem controle de acesso/restauração. O guia histórico `DEPLOY_RENDER.md` contém procedimento de migração e descreve passos operacionais; revisar cuidadosamente contra o ambiente real antes de usar, pois comandos podem escrever em produção. Não executar migração como parte desta auditoria.
