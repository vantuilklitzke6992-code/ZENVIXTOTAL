# Histórico de alterações documentais

| Data | Alteração |
|---|---|
| 2026-12-03 | Reconstrução da documentação em `docs/` baseada em inspeção do código versionado; diferenças antigas e riscos foram identificados, sem editar código de aplicação ou executar deploy/migração. |
| 2026-12-03 | Auditoria confrontou documentos com handlers, rotas, schema e configuração. O registro descreve o estado observado nesta revisão; código-fonte foi posteriormente alterado na fase corretiva descrita abaixo. |

## Fontes históricas mantidas

Na raiz permanecem `README.md`, `AUDITORIA_COMPLETA.md`, `AUDITORIA_RESULTADO_FINAL.md`, `DOCUMENTACAO_MANUTENCAO_SOFTWARE.md` e `LEIA_PRIMEIRO.txt`. `docs/DEPLOY_RENDER.md` é a orientação anterior de deploy/migração, preservada para rastreabilidade. Esses arquivos não foram removidos nem reescritos nesta reconstrução. Consultar primeiro este índice para o entendimento técnico atual.

## Histórico Git

O histórico disponível foi consultado; commits recentes incluem `fec06c2` (documentação de passos de migração), `470ae3e` (deploy Render), `7d79ffe` (sessão e configuração Socket.IO) e `8d96636` (remoção de documentos privados em moderação). A descrição dos commits serve como pista histórica, não substitui inspeção do diff/código nem prova o estado operacional.

## 2026-12-03 — Modernizacao corretiva

Centralizados ambiente, validacao de conta/sessao e estados de servico; adicionados CSRF global, autorizacao Socket.IO, rate limiting persistido, FK SQLite, validacao de valores, elegibilidade explicita, anonimização transacional, serializacao das invariantes concorrentes, protecao Docker, usuario nao-root, health check e falha HTTP no workflow. Testes de regressao cobrem esses fluxos e a suite completa passou com 156 testes. Recuperacao de senha por email, validacao PostgreSQL/Neon e configuracao operacional continuam pendentes.
