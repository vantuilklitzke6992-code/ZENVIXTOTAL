# Arquitetura

## Estrutura e responsabilidades

| Caminho | Responsabilidade observada |
|---|---|
| `app.py` | Cria/importa a aplicação, contém a maioria dos endpoints HTTP, consultas e regras de serviço/chat e handlers Socket.IO. |
| `utils/app_init.py` | Configura Flask, ambiente, sessão, Socket.IO, caminhos e filtros; chama inicialização do banco e bootstrap opcional de admin durante importação. |
| `routes/auth.py` | Blueprint de cadastro e login, validação de campos e recebimento de arquivos. |
| `routes/public.py` | Blueprint da home pública. |
| `utils/db.py` | Configuração e conexão SQLite/PostgreSQL, tradução SQL, criação/ajustes de esquema e bootstrap de admin. |
| `services/provider_service.py` | Consultas e enriquecimento de prestadores e recomendações. |
| `utils/security.py`, `uploads.py`, `presence.py` | CSRF global via `before_request`, assinatura/formato de uploads e presenca por SID em memoria do processo. |
| `templates/`, `static/` | Interface server-rendered, estilos, JavaScript, PWA e dados públicos locais. |
| `tests/` | Testes de integração/comportamento e compatibilidade SQL. |

`models/` e `socket_handlers/` existem, mas a inspeção não encontrou neles a camada central de modelos/handlers: o modelo relacional está definido em `utils/db.py` e os eventos em `app.py`. Não assumir separação efetiva só pelo nome dos diretórios.

## Inicialização e dependências

`app.py` importa `app` e `socketio` de `utils/app_init.py`. A importação carrega `.env`, valida ambiente/banco, configura segurança Socket.IO e executa `init_db()` e `ensure_admin_user()` em contexto Flask. Portanto importar a aplicação pode criar/ajustar tabelas e semear categorias; em produção também pode inserir/validar admin caso as variáveis sejam definidas. `python app.py` inicia Socket.IO; em desenvolvimento tenta abrir navegador. `async_mode` é explicitamente `threading` apenas em desenvolvimento; fora dele fica automático. `eventlet` está em `requirements.txt`, então o backend de produção pode ser Eventlet, sujeito à seleção feita pela versão instalada.

```mermaid
flowchart LR
  Browser[Browser] --> Flask[Flask: app.py]
  Browser <-->|Socket.IO| Socket[Flask-SocketIO]
  Flask --> Auth[Blueprint auth]
  Flask --> Public[Blueprint public]
  Flask --> Services[provider_service]
  Flask --> DB[utils/db.py]
  DB --> SQLite[(SQLite)]
  DB --> PG[(PostgreSQL / psycopg)]
  Flask --> Templates[Jinja + static]
```

## Acesso a dados

As funções chamam `get_db()` e em geral executam SQL parametrizado com `?`. A conexão PostgreSQL usa um adaptador que traduz marcadores e subconjunto de sintaxe SQLite. Isso é compatibilidade artesanal, não ORM; diferenças de tipos, transações, migrações e SQL não coberto podem divergir. A conexão é armazenada em `flask.g` e fechada no teardown.

## Comunicação em tempo real

Socket.IO compartilha a sessão Flask. A presença global é um `set` Python (`utils/presence.py`). Salas privadas são unidas após checagem de participante/participação. O comportamento multiworker e persistência de presença não estão comprovados; veja [chat](CHAT_E_COMUNICACAO.md).

## Modernizacao corretiva (03/12/2026)

Foram adicionados `utils/environment.py` para classificar ambientes e controles centrais de conta/sessao no `before_request`. `auth_version` revoga cookies assinados antigos. Escritas check-then-write de servicos, propostas, avaliacoes e conversas usam serializacao especifica por banco. A aplicacao ainda concentra rotas e acesso a dados em `app.py` e `utils/db.py`; a reorganizacao arquitetural permanece incremental.
