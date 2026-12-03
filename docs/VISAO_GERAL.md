# Visão geral

## Objetivo e escopo

O código implementa um marketplace para conectar clientes a profissionais e empresas prestadoras de serviço. Há cadastro por perfil, busca de prestadores, solicitação e acompanhamento de serviços, avaliações, favoritos, administração, mensagens privadas e chat associado a serviço.

Este documento descreve a versão legada representada pelo repositório, não o Zenvix Connect 2.0 nem um serviço remoto.

## Usuários e estados

Os tipos gravados são `cliente`, `profissional`, `empresa` e `admin`. Clientes recebem `approval_status="Ativo"` no cadastro e entram na sessão; profissionais e empresas começam como `Pendente` e aguardam aprovação administrativa. Regras de cadastro estão em `routes/auth.py`; controle e dashboards estão em `app.py`.

## Tecnologias observadas

- Python e Flask, templates Jinja e sessão Flask assinada.
- SQLite local; PostgreSQL com `psycopg` através de `utils/db.py`.
- Flask-SocketIO para presença e eventos de chat.
- CSS e JavaScript próprios, além de manifest/service worker de PWA.
- Docker e GitHub Actions, com acionamento configurado para Render.

## Limites de certeza

Os testes comprovam apenas casos cobertos por `tests/`. O repositório não prova disponibilidade, configuração efetiva ou sucesso de deploy no Render, configuração real do banco remoto, política operacional de retenção ou comportamento de produção em múltiplos processos. Ver [infraestrutura](INFRAESTRUTURA.md) e [limitações](LIMITACOES_E_PROBLEMAS.md).
