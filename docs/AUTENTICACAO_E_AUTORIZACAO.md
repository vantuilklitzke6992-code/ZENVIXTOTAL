# Autenticação e autorização

## Sessão HTTP

Login compara senha com `check_password_hash`; cadastro grava `generate_password_hash`. Sucesso limpa a sessão anterior e grava `user_id`, `user_name`, `user_type` e `approval_status`. A sessão padrão Flask é cookie assinado, não um armazenamento de sessão de servidor. Logout está em `/logout`.

O endpoint `/forgot-password` não implementa redefinição: no POST, consulta se o email existe, descarta o resultado e exibe mensagem genérica; não há token, persistência, envio de email ou etapa para definir nova senha no código examinado. O controle protege contra resposta distinta para email inexistente, mas não torna o fluxo funcional.

## Autorização

As rotas usam verificações locais de sessão e tipo, por exemplo helpers de autenticação/admin em `app.py`; não há camada global declarativa de permissões. Cada nova rota deve verificar autenticação, perfil, estado de aprovação e propriedade/participação dos registros no backend. Identificadores fornecidos pelo cliente não são autorização.

`user_can_access_service_chat()` verifica se usuário corresponde a cliente ou profissional do serviço. Conversas privadas usam `conversa_participantes`. A rota administrativa de documentos verifica admin antes de devolver o conteúdo. Os testes `test_chat_consolidation.py` e `test_private_uploads.py` cobrem cenários selecionados.

## CSRF

`utils/security.py` gera token aleatorio na sessao e compara com `secrets.compare_digest`. Um `before_request` global exige token para metodos HTTP diferentes de GET/HEAD/OPTIONS/TRACE. Formularios enviam `_csrf_token` e chamadas JavaScript podem usar `X-CSRF-Token`. Logout, criacao de conversa e heartbeat agora sao POST; GET da conversa nao grava recibo de leitura.

## Socket.IO

A conexao exige conta Ativa e `auth_version` atual. `join_conversation` e `join_service` validam associacao antes de entrar nas salas privadas. `mensagem_lida` confirma que o emissor participa da conversa, altera apenas mensagens recebidas e emite payload reconstruido no servidor. Eventos e sessoes sem autenticacao valida sao recusados.

## Limites

Não há MFA. O login possui limite persistido no banco: 15 tentativas por conta e 7 por conta/origem em janela de 15 minutos, com chaves HMAC. Não se afirma proteção geral contra enumeração ou fixação de sessão além do comportamento observado no login. Ver [segurança](SEGURANCA.md).

## Estado de conta e revogacao (03/12/2026)

Login, requisicoes autenticadas e eventos Socket.IO exigem `approval_status = 'Ativo'`; valor nulo nao concede acesso. A coluna `usuarios.auth_version` e copiada para o cookie assinado e comparada a cada requisicao. Aprovacao, recusa, remocao, processamento de exclusao e troca de senha incrementam a versao para invalidar cookies anteriores. Contas pendentes, recusadas e removidas nao autenticam.

Todas as requisicoes HTTP com metodo diferente de GET/HEAD/OPTIONS/TRACE passam pela validacao CSRF global; os tokens continuam vinculados a sessao.
