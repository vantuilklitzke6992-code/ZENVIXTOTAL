# Modelo de dados

Esquema declarado em `utils/db.py:init_db()` mais colunas acrescentadas pelo mesmo arquivo. Tipos são conceituais; PostgreSQL usa `BIGSERIAL` via tradução para chaves automáticas e `BYTEA` para documentos. SQLite legado pode conter diferenças por evolução in-place.

| Tabela | Colunas e principais relações |
|---|---|
| `usuarios` | `id`, `nome`, `email`, `senha`, `telefone`, `cidade`, `tipo`, `bio`, `especialidade`, `empresa_nome`, `estado`, `bairro`, `cpf`, `documento`, `foto_perfil`, `cnpj`, `documento_empresa`, `logo_empresa`, `approval_status`, `status_online`, `ultimo_acesso`, `deletion_requested`, `rejection_reason`, `auth_version`. `id` PK; email único. |
| `documentos_privados` | `usuario_id`, `tipo`, `nome_arquivo`, `mimetype`, `conteudo`; PK composta `(usuario_id,tipo)`, FK usuário. |
| `servicos` | `id`, `cliente_id`, `profissional_id`, `categoria`, `descricao`, `status`, `valor`, `data_solicitacao`, `motivo_cancelamento`, `cliente_confirmou_conclusao`, `profissional_confirmou_conclusao`, `data_cancelamento`, `data_conclusao`, `valor_historico`; FKs de cliente/profissional. |
| `servico_propostas_valor` | `id`, `servico_id`, `valor_anterior`, `valor_proposto`, `proponente_id`, `estado`, `criado_em`, `respondido_em`; FK serviço/proponente. |
| `avaliacoes` | `id`, `cliente_id`, `profissional_id`, `nota`, `comentario`, `servico_id`, `criado_em`, `editado_em`, `edicoes`, `resposta_publica`; FKs usuário/serviço. |
| `favoritos` | `id`, `cliente_id`, `profissional_id`; FKs de usuários. |
| `mensagens` | `id`, `servico_id`, `remetente_id`, `mensagem`, `criado_em`, `apagado`, `apagado_em`, `editado_em`; FKs serviço/remetente. |
| `conversas` | `id`, `criado_em`. |
| `conversa_participantes` | `id`, `conversa_id`, `usuario_id`; FKs conversa/usuário. |
| `conversa_mensagens` | `id`, `conversa_id`, `remetente_id`, `mensagem`, `criado_em`, `lida`, `apagado`, `apagado_em`, `editado_em`; FKs conversa/remetente. |
| `categorias` | `id`, `nome`; nome único e categorias semeadas no boot. |
| `usuario_categorias` | `usuario_id`, `categoria_id`; PK composta e FKs com cascata declarada. |
| `disponibilidade` | `id`, `profissional_id`, `dia_semana`, `horario_inicio`, `horario_fim`; FK usuário. |
| `servicos_empresa` | `id`, `empresa_id`, `titulo`, `descricao`, `valor`; FK usuário. |
| `bloqueios` | `id`, `bloqueador_id`, `bloqueado_id`, `motivo`, `criado_em`, `removido_em`, `ativo`; FKs usuários. Índice único parcial impede repetição ativa do par. |
| `denuncias` | `id`, `denunciante_id`, `denunciado_id`, `servico_id`, `conversa_id`, `descricao`, `criado_em`, `status`, `dados_investigacao`; FKs usuário/serviço/conversa. |
| `mensagem_historico` | `id`, `tabela_origem`, `mensagem_id`, `mensagem_original`, `mensagem_anterior`, `alterado_em`, `usuario_id`; FK usuário. |
| `convites_empresa_profissional` | `id`, `empresa_id`, `profissional_id`, `estado`, `mensagem`, `criado_em`, `atualizado_em`, `resposta_em`, `historico`; FKs usuários. |
| `vinculos_empresa_profissional` | `id`, `empresa_id`, `profissional_id`, `iniciado_em`, `encerrado_em`, `status`, `observacao`; FKs usuários. |
| `login_rate_limits` | `key_hash` (PK), `window_started`, `attempts`; contador persistido para limitação de login, com chave HMAC. |

## Colunas adicionais relevantes

O DDL inicial e os `add_column_if_missing()` definem extensões que não aparecem todas na tabela-resumo:

As colunas marcadas como extensões são adicionadas pelo código em bancos que já existiam; em um banco legado a forma efetiva pode divergir se tiver sofrido alterações externas. `mensagens` e `conversa_mensagens` têm flags de apagamento/edição, e `avaliacoes` tem campos de edição/resposta, mas não foram localizadas rotas HTTP para essas operações; schema não comprova fluxo disponível.

FKs declaradas no DDL: documentos→usuários; serviços→usuários (cliente e profissional); avaliações→usuários e serviços; favoritos→usuários; mensagens→serviços e usuários; propostas→serviços e usuários; disponibilidade e servicos_empresa→usuários; participantes/mensagens privadas→conversas e usuários; usuario_categorias→usuários/categorias com `ON DELETE CASCADE`; bloqueios→usuários; denúncias→usuários/serviços/conversas; histórico→usuários; convites/vínculos→usuários. A maioria não declara `NOT NULL` nem `ON DELETE CASCADE`. As conexões SQLite desta aplicação habilitam `PRAGMA foreign_keys=ON`; isso não prova o estado de conexões externas nem corrige inconsistências preexistentes.

```mermaid
erDiagram
 USUARIOS ||--o{ SERVICOS : cliente_ou_profissional
 USUARIOS ||--o{ DOCUMENTOS_PRIVADOS : possui
 SERVICOS ||--o{ SERVICO_PROPOSTAS_VALOR : recebe
 SERVICOS ||--o{ AVALIACOES : referencia
 USUARIOS ||--o{ CONVERSA_PARTICIPANTES : participa
 CONVERSAS ||--o{ CONVERSA_PARTICIPANTES : inclui
 CONVERSAS ||--o{ CONVERSA_MENSAGENS : contem
 USUARIOS ||--o{ CONVERSA_MENSAGENS : envia
 USUARIOS ||--o{ USUARIO_CATEGORIAS : classificado
 CATEGORIAS ||--o{ USUARIO_CATEGORIAS : categoria
```

O diagrama é resumido: não representa todos os campos/FKs nem a cardinalidade real dos dados históricos. Algumas FKs não declaram `NOT NULL`/unicidade e a aplicação pode impor regras adicionais. A lista exata de colunas adicionais de `servicos` está em `init_db()`; verificar ali antes de migrations. Não usar tabelas/relacionamentos aqui como garantia de integridade referencial em bases legadas.

## Atualizacao do modelo (03/12/2026)

`usuarios.auth_version` e um inteiro nao nulo com default 0, usado para revogar cookies assinados quando senha ou estado de conta mudam. SQLite aplica FKs em cada conexao da aplicacao. Exclusao processada preserva o registro e as relacoes, mas substitui identificadores diretos por valores anonimizados e limpa campos de perfil/documentos. Politica de retencao de mensagens, historicos, avaliacoes e dados relacionais exige definicao operacional/produto.
