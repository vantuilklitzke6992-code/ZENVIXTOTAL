# Deploy e operação

Este documento substitui orientações desatualizadas apenas como guia de entendimento; não executa nem autoriza mudanças em produção. O procedimento operacional legado detalhado está preservado em [DEPLOY_RENDER.md](DEPLOY_RENDER.md) e deve ser comparado ao painel atual antes de uso.

## Pré-requisitos confirmados pelo código

Para `APP_ENV=production`: `SECRET_KEY` não vazia, `SOCKET_ALLOWED_ORIGINS` com origem explícita não curinga e `DATABASE_URL` PostgreSQL válido. Configure também `PORT` conforme plataforma. `ADMIN_EMAIL` e `ADMIN_PASSWORD` devem ser ambos definidos ou ambos ausentes. `PRIVATE_UPLOAD_FOLDER` opcional; não pode ficar dentro de `static/`.

## Caminho configurado

O workflow constrói imagem Docker e aciona deploy Render apenas para `limpeza-tcc`, depois dos testes. O Docker executa `python app.py`. Isso comprova configuração no repositório, não estado atual do serviço.

## Verificações operacionais recomendadas

Antes de deploy, revisar backup restaurável, conexão e schema PostgreSQL, segredos e origens Socket.IO, persistência de documentos, logs e inicialização. Após deploy, validar login, perfis, acesso a documentos e fluxos críticos em ambiente autorizado. Migração de documentos escreve no banco alvo e requer plano de backup/restauração; o script não foi executado nesta missão.

Detalhes sobre sequência histórica, downloads de arquivos e script de migração estão em `DEPLOY_RENDER.md`; podem refletir hipótese operacional específica e não devem ser considerados prova do estado atual do Render.
