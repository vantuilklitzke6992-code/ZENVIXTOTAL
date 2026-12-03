# Decisões arquiteturais e propostas

Este registro descreve decisões observáveis no código. Não as apresenta como aprovação formal de produto.

| ID | Decisão observada | Evidência | Consequência/estado |
|---|---|---|---|
| ADR-L-001 | Flask e páginas Jinja server-rendered são o núcleo. | `utils/app_init.py`, `templates/`. | Mantém interface integrada ao servidor. |
| ADR-L-002 | SQLite no desenvolvimento/teste; PostgreSQL obrigatório em ambiente protegido. | `utils/db.py:_resolve_database_settings`, testes `test_database_protection.py`. | Seleção explícita e validação no boot; diverge do README raiz. |
| ADR-L-003 | Acesso a banco é abstraído por wrapper SQL próprio, sem ORM. | `utils/db.py:_PostgresConnection`, `_translate_sql`. | Portabilidade parcial; ampliar com testes antes de usar nova sintaxe. |
| ADR-L-004 | Documento de verificação vai para tabela BLOB privada. | `documentos_privados`, rota admin, teste de uploads privados. | Aumenta privacidade por acesso e peso de backup; legado em disco permanece como fallback. |
| ADR-L-005 | Flags de confirmação sincronizam estado por trigger; a aplicação exige confirmação dos dois participantes para concluir. | Trigger SQLite/PostgreSQL em `init_db()` e rotas de estado/confirmação em `app.py`. | Regras legadas do banco e dados históricos devem ser revisados ao planejar evolução do esquema. |
| ADR-L-006 | Socket.IO compartilha cookie/sessão e usa salas por usuário, conversa e serviço. | Handlers em `app.py`. | Autorização deve preceder entrada na sala; escala multiworker não estabelecida. |

## Propostas pendentes, sem aprovação

- Adotar migrations versionadas e separar inicialização de schema do import da aplicação.
- Consolidar camada de autorização e manter matriz de permissões coberta por testes; CSRF já é validado globalmente para métodos HTTP mutáveis.
- Usar adapter Socket.IO compartilhado e estado de presença distribuído caso haja múltiplas instâncias.
- Tornar artefatos de deploy imutáveis/versionados e adicionar healthcheck/observabilidade.

As propostas requerem decisão técnica e de produto; não foram implementadas neste trabalho documental.

## Decisoes corretivas (03/12/2026)

1. Status nulo nao concede autenticacao nem elegibilidade de prestador; contas existentes precisam de aprovacao explicita.
2. `auth_version` invalida cookies assinados anteriores sem armazenar sessoes ou segredos em texto puro.
3. Exclusao processada preserva IDs e registros relacionais, anonimiza identificadores diretos, substitui o hash de senha e remove documentos/imagens listados. Nenhum prazo legal de retencao foi inferido.
4. Conclusao exige confirmacao dos participantes; estados desconhecidos ficam invalidos e nao retornam a Pendente.
5. Rate limiting persistido no banco usa chaves HMAC para suportar workers compartilhando a mesma base; recuperacao de senha aguarda infraestrutura de email.
