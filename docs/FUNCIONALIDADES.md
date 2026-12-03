# Funcionalidades

Inventário baseado nas rotas, templates e testes existentes. “Presente” indica código encontrado, não validação de ponta a ponta em produção.

| Área | Implementação observada | Evidência de teste |
|---|---|---|
| Home, busca e perfil público | `routes/public.py`, `app.py`, `services/provider_service.py`, templates `public/` e `profissionais.html`. Filtros incluem texto/categoria/cidade e presença. | Testes de UI e performance cobrem aspectos selecionados. |
| Cadastro/login | Blueprint `routes/auth.py`, hash de senha, validações de perfil/localidade e aprovação. | `test_registration_location.py`, `test_registration_ui.py`. |
| Dashboards | Cliente, profissional, empresa e admin renderizados em `app.py`/templates. | Cobertura funcional não exaustiva. |
| Perfil e credenciais | Edição de perfil, alteração autenticada de senha e solicitação de exclusão em `/perfil`, `/perfil/alterar-senha`, `/perfil/excluir-conta`. | Sem teste específico abrangente identificado. |
| Recuperação de senha | A tela `/forgot-password` dá resposta genérica após consulta do email; não há emissão de token, email ou redefinição de senha. Não é recuperação funcional. | Sem implementação/teste de fluxo de redefinição. |
| Solicitação e gerenciamento de serviço | Criar serviço, propor valor, aceitar/recusar, transitar estado, cancelar e confirmar conclusão. | `test_service_flow.py`. |
| Recusa do servico | Prestador vinculado pode recusar somente `Pendente` ou `Negociando`; `Recusado` e terminal. | Validacao de estado implementada; cobertura de rota pode ser ampliada. |
| Chat por serviço | `mensagens`, sala `service_<id>`, autorização dos participantes. | `test_chat_consolidation.py`. |
| Conversa privada | Conversas e participantes persistidos; mensagens, estado lido e eventos. | `test_chat_consolidation.py`. |
| Avaliações/favoritos/disponibilidade | Rotas e tabelas em `app.py` e `utils/db.py`. | Cobertura parcial nos testes. |
| Moderação/conta | Aprovação, documentos administrativos e fluxo de exclusão. Tabelas `denuncias`, `bloqueios` e `mensagem_historico` existem, mas não foram localizadas rotas HTTP correspondentes nesta aplicação; não afirmar denúncia/bloqueio/edição de mensagem como fluxos disponíveis. | `test_private_uploads.py` cobre partes da limpeza e privacidade. |
| PWA | Manifest, ícones, service worker com ativos públicos e registro condicionado a contexto seguro. | `test_pwa.py`. |
| Presença | Heartbeat HTTP e eventos connect/disconnect atualizam `status_online`/`ultimo_acesso`; conjunto em memória também é usado na interface. | Cobertura específica limitada; múltiplos workers não validados. |
| Convites/vínculos empresa-profissional | Tabelas presentes; interface e regras precisam de revisão de uso antes de prometer fluxo completo. | Sem cobertura identificada para regra total. |

Nenhum processamento de pagamento foi encontrado no escopo revisado. Categorias sem uso visível em interface não devem ser tratadas como funcionalidade completa apenas porque existem no esquema.
