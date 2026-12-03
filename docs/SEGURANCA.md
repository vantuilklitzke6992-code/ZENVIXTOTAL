# Segurança

Este inventário separa mecanismos encontrados de garantias ainda não comprovadas. Referências: `utils/app_init.py`, `utils/security.py`, `routes/auth.py`, `utils/uploads.py`, `app.py` e testes associados.

| Área | Estado observado | Limite / validação necessária |
|---|---|---|
| Senhas | Hash via Werkzeug no cadastro/bootstrap; verificação no login; limite persistido por conta e conta/origem em janela de 15 min, com chaves HMAC. | Algoritmo/política de custo efetiva depende da versão Werkzeug e dos hashes legados. Sem MFA. |
| Segredo de sessão | `SECRET_KEY` obrigatória em `APP_ENV=production`; fora disso pode gerar chave efêmera. | Mudança da chave invalida sessões. Não avaliar valor real sem inspecionar secret manager. |
| Cookie | HttpOnly, SameSite=Lax; Secure desativado apenas nos ambientes locais/teste. | HTTPS e proxy devem estar corretos no deploy. |
| CSRF | Token de sessao e compare_digest, validado globalmente para metodos mutaveis. | Logout/criacao de conversa sao POST; GET nao grava recibos; heartbeat requer CSRF. Recuperacao de senha continua sem reset funcional. |
| SQL | Consultas com parâmetros em grande parte; camada traduz SQL para PostgreSQL. | `add_column_if_missing` interpolará nomes internos. Não é justificativa para SQL dinâmico com entrada externa. Testes cobrem tradução, não toda injeção. |
| XSS | Jinja escapa HTML por padrão; teste do chat verifica conteúdo malicioso renderizado como texto; JS usa construção de DOM em áreas examinadas. | Revisar todo uso de `safe`, HTML dinâmico, atributos e demais templates ao alterar interface. |
| Uploads | Extensões permitidas e assinatura de conteúdo PNG/JPEG/PDF, nome UUID e limite Flask de 16 MiB. | Ler assinatura não substitui antivírus/validação de parser; limites por arquivo e conteúdo integral requerem revisão. |
| Documentos | Conteúdo em `documentos_privados` e rota admin dedicada; pasta privada bloqueada caso dentro de `static`. | `app.py` ainda contém fallback legado para arquivos no disco. Revisar autorização, migração e persistência do filesystem em produção. |
| WebSocket | Origens configuráveis; ambientes protegidos exigem origens explícitas. Conexão verifica conta e versão; entrada em sala e recibo de leitura verificam participação. | Confirmar configuração implantada e revisar demais emissões/handlers em cada mudança. |
| Banco | Ambientes protegidos exigem PostgreSQL e URLs validadas; erro de conexão é sanitizado. | Sem auditoria do banco real, TLS, backups, papéis, retenção ou privilégios. |

## Situação de segurança

- **Implementado:** hash de senha, limite persistido de login, cookies com atributos definidos, segredo obrigatório e origem explícita Socket.IO em ambientes protegidos, CSRF global para métodos mutáveis, validação de assinatura de upload e checagens de participação/admin nos fluxos examinados.
- **Parcial:** autorização por perfil/objeto e proteção de documentos, pois dependem de verificações por rota; XSS depende também do uso seguro do DOM em cada componente.
- **Não localizado no escopo auditado:** MFA, serviço antivírus, política central de autorização e gestão centralizada de sessão.
- **Precisa de teste operacional:** configuração real de TLS/proxy, CORS, acesso a arquivos, segredo e banco no Render, restauração de backup e isolamento em execução multiworker.

## Achados específicos desta revisão documental

- **Auditoria anterior:** CSRF em GET mutavel e autorizacao de `mensagem_lida` foram corrigidos nesta fase; recuperacao de senha continua pendente por falta de email.

- **Recuperação:** `/forgot-password` é apenas uma resposta genérica; não há recuperação de senha funcional no código examinado.

Não existe evidência suficiente para declarar o sistema “100% seguro” ou pronto para produção.

## Correcoes de seguranca aplicadas (03/12/2026)

- CSRF e validado globalmente para metodos HTTP que alteram estado. Heartbeat requer token. Logout e criacao de conversa usam POST. GET de conversa nao atualiza recibos de leitura; o evento Socket.IO autorizado faz a atualizacao.
- Socket.IO rejeita conexoes sem conta ativa e compara `auth_version`. Entrada em conversa/servico e evento `mensagem_lida` validam identidade e participacao; o servidor ignora identidade enviada no payload.
- Ambientes staging, producao e desconhecidos exigem segredo persistente e origens Socket.IO explicitas; debug nesses ambientes interrompe a inicializacao.
- Login persiste contadores HMAC no banco para limitar a 15 tentativas por conta e 7 por conta/origem em 15 minutos. Os valores de conta/origem nao sao armazenados em claro. WAF/proxy externo nao foi verificado.
- Docker ignora bancos/uploads privados e executa como usuario sem privilegio. Exclusao processada anonimiza perfil e move arquivos para nomes temporarios inacessiveis antes de confirmar a transacao.

Esses controles nao provam ausencia de XSS ou SQL Injection. Revisao dinamica e configuracao de seguranca operacional continuam necessarias.
