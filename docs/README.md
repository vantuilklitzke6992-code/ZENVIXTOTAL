# Documentação técnica — Zenvix Connect legado

Este índice descreve a implementação encontrada neste repositório. A aplicação inicializa por `app.py`; o estado verificável da documentação corresponde ao código presente na revisão Git `fec06c2` e não certifica um ambiente implantado.

## Leitura recomendada

1. [Visão geral](VISAO_GERAL.md) e [arquitetura](ARQUITETURA.md).
2. [Contas e perfis](CONTAS_E_PERFIS.md), [autenticação e autorização](AUTENTICACAO_E_AUTORIZACAO.md) e [segurança](SEGURANCA.md).
3. [Banco de dados](BANCO_DE_DADOS.md) e [modelo de dados](MODELO_DE_DADOS.md).
4. [Funcionalidades](FUNCIONALIDADES.md), [fluxos](FLUXOS_DO_SISTEMA.md), [chat](CHAT_E_COMUNICACAO.md) e [uploads](ARQUIVOS_E_UPLOADS.md).
5. [Rotas HTTP](API_E_ROTAS.md), [frontend](FRONTEND.md), [configuração](CONFIGURACAO.md), [infraestrutura](INFRAESTRUTURA.md) e [deploy](DEPLOY.md).
6. [Testes](TESTES.md), [manutenção](MANUTENCAO.md), [limitações e riscos](LIMITACOES_E_PROBLEMAS.md), [decisões arquiteturais](DECISOES_ARQUITETURAIS.md) e [histórico](HISTORICO_DE_ALTERACOES.md).

## Critério de evidência

Afirmações descrevem o código e os testes versionados, com referências a caminhos relevantes. Testes existentes confirmam cenários específicos, não a ausência de falhas. Não foi feito deploy nem auditoria do serviço remoto. A documentação legada na raiz (`../README.md`, `../AUDITORIA_*.md`, `../DOCUMENTACAO_MANUTENCAO_SOFTWARE.md`, `../LEIA_PRIMEIRO.txt`) e a orientação histórica `DEPLOY_RENDER.md` permanecem preservadas; afirmações absolutas desses documentos não são consideradas atuais sem evidência. O guia histórico de Render contém instruções que contradizem o workflow presente e deve ser lido com o aviso do próprio arquivo.

## Estado da revisão

- Fonte principal examinada: `app.py`, `routes/`, `models/`, `services/`, `utils/`, `socket_handlers/`, templates, estáticos, testes, Docker e workflow.
- Evidência de testes: arquivos em `tests/`; na fase corretiva, a suíte completa foi executada e passou com 156 testes.
- Histórico Git consultado até `fec06c2`; histórico pode não conter todas as decisões ou estado de produção.
- Datas, valores e disponibilidade de serviços remotos são deliberadamente tratados como configuração externa.

## Relatório resumido

A aplicação é um marketplace Flask com SQLite local e suporte PostgreSQL via camada própria, páginas Jinja, armazenamento de documentos privados em BLOB e eventos Socket.IO. O modo assíncrono fora do desenvolvimento depende da seleção automática do Flask-SocketIO. A maior parte das rotas e regras está concentrada em `app.py`; autenticação/cadastro e página pública são Blueprints. Riscos e lacunas de evidência estão listados em [limitações](LIMITACOES_E_PROBLEMAS.md). Nenhuma funcionalidade foi declarada “100% funcional” ou “100% segura”.

## Auditoria corretiva — 03/12/2026

O comportamento atualizado e as pendencias da fase corretiva estao registrados em `HISTORICO_DE_ALTERACOES.md`, `LIMITACOES_E_PROBLEMAS.md` e nos documentos tematicos. A validacao completa executada nesta fase: 156 testes aprovados; PostgreSQL/Neon, build Docker e configuracao de producao nao foram exercitados.
