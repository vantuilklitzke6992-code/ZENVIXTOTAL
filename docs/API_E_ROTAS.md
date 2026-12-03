# API e rotas

## Guardas globais

- Uma sessao HTTP so permanece valida quando o usuario existe, tem `approval_status = 'Ativo'` e a sessao contem o `auth_version` atual. Aprovacao, recusa, remocao, exclusao processada e troca de senha revogam cookies anteriores.
- `before_request` valida CSRF para metodos diferentes de GET, HEAD, OPTIONS e TRACE. Tokens podem vir do formulario ou de `X-CSRF-Token`.
- O tipo e a propriedade/participacao continuam verificados por rota; CSRF nao substitui autorizacao por objeto.

## Inventário de rotas HTTP

| Metodo | Rota | Acesso/regra principal |
|---|---|---|
| GET/POST | `/login` | Publica; POST valida credenciais, conta Ativo e rate limit persistido. |
| GET/POST | `/cadastro` | Publica; POST exige CSRF; clientes ficam Ativo, prestadores Pendente. |
| GET/POST | `/forgot-password` | Publica e CSRF no POST; fluxo de redefinicao/email nao implementado. |
| POST | `/logout` | Sessao ativa e CSRF; GET retorna 405. |
| GET | `/` | Pública; página inicial do blueprint `public`. |
| GET | `/dashboard` | Sessão obrigatória; redireciona ao painel conforme tipo. |
| GET | `/dashboard-cliente`, `/dashboard-profissional`, `/dashboard-empresa` | Sessão e tipo correspondente; mostram painel e dados próprios. |
| GET | `/admin` | Apenas sessão de admin; lista/modera dados administrativos. |
| POST | `/admin/aprovar-usuario/<user_id>`, `/admin/recusar-usuario/<user_id>` | Admin; CSRF; alvo profissional/empresa sujeito à validação da rota. |
| POST | `/admin/remover-usuario/<user_id>`, `/admin/processar-exclusao/<user_id>` | Admin; CSRF; remoção/anonimização e revogação de sessão conforme fluxo. |
| POST | `/admin/categorias` | Admin; CSRF; gestão de categorias. |
| GET/POST | `/perfil` | Usuário autenticado; lê/atualiza o próprio perfil. |
| GET/POST | `/perfil/alterar-senha` | Usuário autenticado; altera a própria senha e revoga sessões antigas; POST exige CSRF. |
| GET/POST | `/perfil/excluir-conta` | Usuário autenticado; registra solicitação de exclusão própria; POST exige CSRF. |
| GET | `/profissionais` | Publica; lista profissionais/empresas explicitamente Ativos. |
| GET | `/profissional/<id>`, `/empresa/<id>` | Publicas; perfil precisa ser do tipo correspondente e Ativo. |
| POST | `/favorito/<provider_id>/toggle` | Cliente autenticado; CSRF; altera favorito do próprio cliente. |
| GET/POST | `/solicitar-servico/<provider_id>` | Sessao cliente; alvo e profissional/empresa Ativo; POST exige CSRF. |
| POST | `/conversar/<partner_id>` | Sessao ativa, parceiro existente e diferente do emissor; cria/recupera conversa; CSRF. |
| GET/POST | `/conversa/<conversation_id>` | Participante; GET so renderiza, POST envia mensagem e exige CSRF. O evento Socket.IO autorizado registra leitura. |
| GET/POST | `/servico/<service_id>/chat` | Participante do servico; POST exige CSRF. |
| POST | `/servico/<id>/atualizar-status` | Prestador Ativo vinculado; transicao permitida; conclusao dupla via endpoint proprio. |
| POST | `/servico/<id>/confirmar-conclusao` | Um dos participantes; CSRF e estado verificados. |
| POST | `/servico/<service_id>/propor-valor`, `/servico/<service_id>/proposta-valor/<proposal_id>/aceitar`, `/servico/<service_id>/proposta-valor/<proposal_id>/recusar` | Participantes; CSRF, proposta e estado verificados; autor da proposta não pode respondê-la. |
| POST | `/servico/<id>/recusar`, `/servico/<id>/cancelar` | Prestador vinculado pode recusar apenas Pendente/Negociando; cancelamento por participante elegivel. |
| GET/POST | `/avaliar/<id>` | Cliente dono de servico concluido; POST exige CSRF e serializa verificacao de duplicidade. |
| POST | `/disponibilidade/adicionar`, `/disponibilidade/<id>/remover` | Profissional Ativo; CSRF; remocao verifica titularidade. |
| POST | `/empresa/servico/adicionar`, `/empresa/servico/<id>/remover` | Empresa Ativa; CSRF; remocao verifica titularidade. |
| GET | `/meus-servicos` | Usuário autenticado; lista serviços em que participa. |
| GET | `/chat`, `/chat/` | Sessão autenticada; página geral de conversas. |
| POST | `/presenca/heartbeat` | Sessao atual e token CSRF obrigatorios. |
| GET | `/healthz` | Publica; consulta `SELECT 1` no banco configurado e devolve 503 se falhar. |
| GET | `/admin/documento/<user_id>/<type>` | Admin Ativo; tipo de documento permitido e arquivo privado. |

## Socket.IO

`connect` rejeita sessao ausente, conta nao Ativa ou versao antiga. `join_conversation` e `join_service` verificam participacao. `mensagem_lida` exige participante, atualiza mensagens recebidas e emite payload reconstruido pelo servidor.

A tabela e representativa, nao substitui os decorators atuais em `app.py`, `routes/auth.py` e `routes/public.py`.
