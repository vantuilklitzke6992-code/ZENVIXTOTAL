# Manutenção

## Pontos de acoplamento

`app.py` contém a maioria das rotas e regras; `utils/db.py` mistura bootstrap, schema e tradução SQL multi-backend. Alterações em estados de serviço devem sincronizar helpers Python, rotas, templates e trigger. Alterações no modelo exigem compatibilidade SQLite e PostgreSQL e tratamento de dados existentes.

## Processo seguro de alteração

1. Encontrar endpoint, template, tabela e regra afetados com busca no repositório.
2. Confirmar comportamento atual em código e testes relevantes.
3. Projetar compatibilidade dos dados antes de mexer em `init_db()`; não há migrations versionadas.
4. Revisar autorização por objeto, CSRF e escaping para qualquer fluxo novo.
5. Rever ambos os backends, conexão/transações, atualização do schema e rollback.
6. Executar testes em ambiente isolado antes de integrar; ambiente protegido rejeita SQLite.
7. Para mudança documental, atualizar links e a data/estado no histórico.

## Manutenção de documentos antigos

`DOCUMENTACAO_MANUTENCAO_SOFTWARE.md` e auditorias na raiz são fontes históricas; vários trechos fazem afirmações absolutas incompatíveis com o nível de evidência atual. Mantê-los preservados até política explícita de arquivamento; esta nova documentação é o índice técnico atual.
