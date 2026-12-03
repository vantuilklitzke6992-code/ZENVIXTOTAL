# Contas e perfis

## Tipos e estado inicial

| Tipo | Cadastro público | Estado inicial observado | Acesso |
|---|---|---|---|
| `cliente` | Sim | `Ativo` | Acesso ao dashboard após cadastro; pode solicitar serviços e avaliar conforme elegibilidade. |
| `profissional` | Sim | `Pendente` | Aguarda análise administrativa. |
| `empresa` | Sim | `Pendente` | Aguarda análise administrativa. |
| `admin` | Não no formulário comum | Campo de tipo `admin` | Rotas administrativas verificam tipo na sessão; bootstrap por `ADMIN_EMAIL` e `ADMIN_PASSWORD` é opcional. |

Fonte: `routes/auth.py`, `app.py` e `ensure_admin_user()` em `utils/db.py`.

## Perfil e visibilidade

`usuarios` guarda dados pessoais, localização, perfil e referências a nomes de arquivos. Perfis públicos de prestadores são renderizados em `/profissional/<id>` ou `/empresa/<id>`, mediante seleção dos campos e regras em `render_public_provider_profile`. CPF/CNPJ e comprovantes não devem ser tratados como informação pública; documentos têm rota administrativa autenticada.

## Aprovação, presença e encerramento

`approval_status`, `deletion_requested` e `rejection_reason` representam estados administrativos. `status_online` e `ultimo_acesso` guardam presença; a lista online também existe em memória e pode divergir do banco após reinicialização/múltiplos workers. Solicitação de exclusão não é a mesma coisa que exclusão física imediata; consulte a rota administrativa correspondente.

## Bootstrap do administrador

`ADMIN_EMAIL` e `ADMIN_PASSWORD` precisam ser configurados juntos ou ambos ausentes. A senha é armazenada via Werkzeug hash. A configuração padrão declarada em `app_init.py` para `ADMIN_EMAIL` não basta para criar conta porque `ensure_admin_user()` lê o ambiente sem fallback. O bootstrap executa na inicialização/importação e pode falhar se o email existente não for admin.
