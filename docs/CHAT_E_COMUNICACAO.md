# Chat e comunicação

## Dois contextos persistidos

1. **Chat de serviço:** tabela `mensagens`, ligada a `servicos`; sala Socket.IO `service_<id>`. Acesso deve ser restrito ao cliente/profissional do serviço por `user_can_access_service_chat()`.
2. **Conversa privada:** `conversas`, `conversa_participantes`, `conversa_mensagens`; sala `conversation_<id>`, criada/juntada após confirmar participação.

`app.py` contém endpoints, consultas e handlers. `static/js/main.js` e templates de chat implementam a interface; o servidor continua sendo responsável por autorização. Eventos identificados: `connect`, `join_conversation`, `disconnect`, `join_service`, `mensagem_lida`; o servidor emite eventos de novas mensagens e presença nos fluxos de gravação.

## Autorização e ciclo

`connect` usa `session.user_id`, marca usuário online e entra em `global`/`user_<id>`. `join_conversation` confirma linha de participante; `join_service` confirma participação no serviço antes de entrar. A rota HTTP persiste mensagens e emite `nova_mensagem_conversa`, `nova_notificacao` e `mensagem_recebida` no fluxo privado, e atualização para sala de serviço no fluxo do serviço. O estado salvo e consultas de não lidas não dependem de Socket.IO.

## Limites técnicos

- Presença em `online_users` é memória de processo, não registro distribuído; banco mantém status/último acesso e pode ficar inconsistente com múltiplos workers ou desconexão abrupta.
- Não foi encontrada fila/adapter Socket.IO externo; compatibilidade com múltiplos processos precisa validação.
- Mensagens são texto; renderizar como texto e manter escaping é requisito para XSS.
- Verificar evento `mensagem_lida` e qualquer possibilidade de usuário não participante emitir payload que provoque notificação a terceiros.
- Achado da auditoria anterior, corrigido nesta fase: `mensagem_lida` agora exige que o emissor seja participante, atualiza somente mensagens recebidas e reconstrói o payload no servidor. A cobertura de teste valida usuário não participante e payload forjado.
- Não há evidência de garantia de entrega, ordenação ou retenção formal.

Testes relacionados: `tests/test_chat_consolidation.py`, incluindo acesso ao chat de serviço e renderização de mensagem maliciosa em cenários selecionados.

## Autorizacao e presenca atualizadas (03/12/2026)

Conexao Socket.IO exige conta ativa e versao de sessao atual. Confirmacao `mensagem_lida` somente marca mensagens quando o emissor e participante; a notificacao e reconstruida no servidor. Criacao de conversa requer POST/CSRF e GET de conversa nao escreve recibos. Presenca conta SID por usuario dentro do processo atual; configuracao multiworker/armazenamento compartilhado nao foi comprovada nem habilitada.
