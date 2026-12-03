# Limitacoes e pendencias

## Pendencias tecnicas atuais (03/12/2026)

- **Recuperacao de senha:** solicitacao generica existe, mas redefinicao segura depende de email/infraestrutura nao configurada. Nenhum envio foi simulado.
- **Precisao monetaria:** entrada usa Decimal, valida finitude/limite e arredonda para centavos; colunas continuam REAL, portanto a persistencia/calculos nao asseguram precisao decimal exata.
- **PostgreSQL/Neon:** locks e SQL foram implementados para ambos os backends, mas somente SQLite foi exercitado nesta fase. Nenhum banco operacional foi consultado.
- **Dados existentes:** nao foi feita verificacao de usuarios com status nulo, duplicatas logicas, FKs orfas ou documentos pendentes. FKs agora sao aplicadas em conexoes SQLite; nao se apagam dados automaticamente.
- **Retencao:** exclusao processada anonimiza perfil, substitui hash da senha, remove documentos/imagens e preserva registros relacionais. Prazo para historicos, mensagens, avaliacoes e registros administrativos continua sem decisao. Falha ao remover arquivo ja staged deixa nome oculto `.deletion-*` para recuperacao operacional.
- **Presenca:** SIDs sao contados no processo atual; escalabilidade multiworker/adapter compartilhado nao foi configurada nem comprovada.
- **Deploy:** webhook falha em HTTP nao exitoso. Health check da aplicacao so e feito se `RENDER_HEALTHCHECK_URL` estiver configurado como variable no GitHub Actions. Nenhum deploy ou painel foi acessado.
- **Uploads e contexto Docker:** exclusoes do `.dockerignore` foram verificadas no arquivo; nenhuma imagem foi construida nem inspecionada. Analise antivírus/conteudo complexo nao foi implementada.
- **Seguranca dinamica:** a suite nao e teste de penetracao. XSS, SQL Injection e seguranca de dependencias continuam sujeitos a validacao continua; controles externos/proxy/WAF nao foram verificados.

## O que foi implementado e executado

- Sessao exige estado Ativo e versao atual; status nulo nao autentica.
- CSRF global em metodos mutaveis, logout/criacao de conversa POST e heartbeat protegido.
- Socket.IO valida sessao, versao, salas e participacao em recibos de leitura.
- Rate limit de login persistido no banco: 15 tentativas por conta e 7 por conta/origem em janela de 15 minutos; chaves HMAC evitam gravar identificadores em claro.
- Estados explicitos de servico, elegibilidade de prestadores e consulta de pedidos ativos centralizadas.
- Escritas check-then-write serializadas. Teste SQLite concorrente passou.
- `PRAGMA foreign_keys=ON` em cada conexao SQLite.
- Exclusao anonimizada com arquivos movidos para staging oculto antes do commit; teste de falha de staging e recuperacao passou.
- Contexto Docker protegido, processo nao-root, endpoint `/healthz` e workflow com `curl --fail`.

A validacao completa de `tests/` passou: 156 testes. PostgreSQL, Docker, Render e configuracao de producao nao foram exercitados.
