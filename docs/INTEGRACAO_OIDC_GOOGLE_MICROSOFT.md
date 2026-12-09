# Especificação técnica: OIDC com Google e Microsoft

**Status:** implementação inicial parcial concluída em ambiente local; dependente de credenciais externas, banco temporário, testes OIDC e validação de provedor antes de produção.
**Escopo aprovado:** contas Google; contas Microsoft pessoais, corporativas e escolares; login tradicional preservado; OpenID Connect.

Esta especificação registra o estado observado no código e as salvaguardas obrigatórias. A implementação inicial ficará limitada ao login de identidades previamente vinculadas e à vinculação de contas locais após reautenticação por senha. Cadastro OIDC, contas sem senha local e desvinculação ficam bloqueados até que existam verificação de e-mail e recuperação independente de conta. A configuração externa e a validação em ambiente controlado também serão necessárias antes de produção.

## 1. Estado atual do projeto

### Autenticação e sessão

- `routes/auth.py` implementa `POST /login` e `POST /cadastro`. O login procura `usuarios.email`, verifica `usuarios.senha` com Werkzeug e só autentica quando `approval_status == 'Ativo'`.
- O cadastro tradicional oferece `cliente`, `profissional` e `empresa`. Cliente é criado como `Ativo`; profissionais e empresas exigem documentos e começam como `Pendente`. Os requisitos de campos, CPF/CNPJ, telefone e uploads são validados no servidor.
- O formulário de login apresenta “E-mail ou CPF”, mas o backend consulta somente `usuarios.email`. Não se deve tratar CPF como identificador OIDC nem pressupor que o login tradicional aceite CPF.
- `usuarios.id` é a identidade interna. `email` é obrigatório e único; `senha` é atualmente `TEXT NOT NULL`. A tabela não possui um modelo ORM.
- A sessão Flask padrão é um cookie assinado, não um armazenamento de sessão de servidor. A aplicação limpa a sessão no login e grava `user_id`, `user_name`, `user_type`, `approval_status` e `auth_version`. Em ambientes protegidos, `SECRET_KEY` é obrigatória; o cookie configura `HttpOnly`, `SameSite=Lax` e `Secure`.
- `app.py` revalida conta ativa e `auth_version` em requisições autenticadas; o acesso Socket.IO também compara essa versão. Aprovação, recusa, remoção, exclusão processada e alteração de senha incrementam `auth_version`.
- CSRF é validado globalmente para métodos mutáveis em `app.py` e também é validado em rotas tradicionais; `utils/security.py` vincula token aleatório à sessão e compara com `secrets.compare_digest`.
- `GET/POST /forgot-password` não realiza recuperação: não cria token, não envia mensagem e não oferece redefinição. `POST /perfil/alterar-senha` exige senha atual. Não foi localizada verificação de e-mail.
- Os estados encontrados incluem `Ativo`, `Pendente`, `Recusado` e `Removado`. Não foi localizada uma política ou estado canônico `Suspenso`; qualquer estado diferente de `Ativo` já é recusado pelo login e pela verificação da sessão.
- A exclusão processada anonimiza o registro do usuário, preserva histórico relacional e incrementa `auth_version`; não exclui fisicamente a linha.

### O que existe de Google/Microsoft

- `templates/auth/login.html` contém botões Google e Microsoft desabilitados, com indicação de integração não configurada. São apenas placeholders de interface.
- `templates/auth/cadastro.html` contém o fluxo tradicional de três etapas e não implementa autenticação externa.
- Não foram encontrados clientes OIDC/OAuth, endpoints de autorização/callback, validação de ID token, associações de identidade externa ou integração parcial em código ativo.
- `requirements.txt` não declara Authlib. A instalação de Authlib no ambiente de execução não foi verificada.

### Banco, inicialização e migrações

- `utils/db.py:init_db()` declara `usuarios` e outras tabelas, adiciona colunas com `add_column_if_missing()` e cria índices. A aplicação aceita SQLite local e PostgreSQL em ambiente protegido.
- A normalização `normalize_usuarios_schema()` é específica de SQLite: se encontra colunas inesperadas, renomeia `usuarios`, recria a tabela, copia colunas reconhecidas e remove a tabela antiga; `repair_usuarios_foreign_keys()` trata referências legadas. Não é uma migração versionada geral.
- `init_db()` é chamado durante a inicialização em `utils/app_init.py`, inclusive ao importar a aplicação, exceto quando `ZENVIX_SKIP_STARTUP_INIT=1`. Por isso, módulos que inicializam a aplicação não devem ser importados em análises ou testes que não tenham isolado explicitamente o banco.
- Não foi localizada uma pasta ou ferramenta formal de migrações versionadas. O teste futuro deve cobrir SQLite e PostgreSQL isolados; uma migração de produção não deve depender de abrir ou reconstruir um banco local protegido.

Referências existentes: [autenticação e autorização](./AUTENTICACAO_E_AUTORIZACAO.md), [modelo de dados](./MODELO_DE_DADOS.md), [segurança](./SEGURANCA.md) e [configuração](./CONFIGURACAO.md).

## 2. Decisões de identidade

1. A identidade externa é exclusivamente o par exato **`issuer` + `subject` (`sub`)**, obtido de um ID token validado. E-mail, nome, `preferred_username`, domínio, `hd`, `tid` ou CPF não substituem esse par.
2. Uma conta Zenvix pode associar várias identidades externas. Cada identidade externa pertence a no máximo uma conta interna; uma restrição única no banco é a autoridade final contra concorrência.
3. E-mail do provedor nunca associa nem mescla automaticamente contas. Mesmo um e-mail verificado igual ao e-mail local apenas informa o usuário sobre o fluxo seguro de login e vinculação.
4. Mudanças, ausência ou desverificação do e-mail no provedor não mudam `usuarios.email` nem a identidade vinculada. Uma troca de e-mail da conta Zenvix exige um fluxo próprio de confirmação.
5. Contas exclusivamente OIDC e `usuarios.senha IS NULL` ficam bloqueadas na implementação inicial: o sistema não tem recuperação de senha real nem recuperação independente de provedor. Não usar hash sentinela ou senha aleatória como substituto.
6. Vincular exige sessão autenticada, reautenticação recente por método que já pertença à conta Zenvix e confirmação explícita. A autenticação recém-realizada no provedor externo, sozinha, não comprova posse da conta local. Desvincular fica indisponível até existir método de acesso e recuperação independente válidos.
7. Provedor e identidade não determinam tipo de usuário, aprovação, privilégios ou papel administrativo. Esses atributos vêm somente do onboarding e das regras existentes do Zenvix.

### Limites da implementação inicial

- Não criar contas por OIDC. O cadastro tradicional permanece disponível e exige senha local. Cadastro por provedor só poderá ser habilitado depois de um fluxo Zenvix de verificação de contato com expiração, uso único, limite de tentativas e proteção contra enumeração.
- Não confiar genericamente em `email_verified`: avaliar as garantias específicas do provedor. A Microsoft pode não retornar e-mail ou não oferecer garantia de verificação; nesses casos, qualquer cadastro futuro exigirá endereço informado pelo usuário e verificação pelo Zenvix.
- Não permitir conta exclusivamente OIDC enquanto não houver recuperação independente e segura. Login pelo provedor não constitui recuperação da conta.
- Permitir login por identidade já vinculada mesmo quando o provedor deixa de retornar e-mail ou o altera.
- Permitir múltiplas identidades do mesmo provedor para uma conta, pois a chave de segurança é `issuer + subject`; produto pode impor posteriormente um limite por provedor.
- Para vinculação inicial, exigir a senha local atual no próprio pedido POST, em sessão ativa e protegida por CSRF. O callback deve ocorrer em até 10 minutos e confirmar que a mesma conta e a mesma versão de autenticação continuam ativas. `auth_time`/`max_age` do provedor não substituem essa reautenticação local.

## 3. Arquitetura e fluxos OIDC

### Componentes propostos

- Um blueprint isolado, por exemplo `routes/oidc.py`, para iniciar e receber login e vinculação; as rotas tradicionais permanecem disponíveis.
- Um serviço, por exemplo `services/oidc_service.py`, para descoberta OIDC, criação de autorização, troca de código, validação de tokens, transações temporárias e resolução de identidade.
- Uma migração aditiva e versionada para identidades externas e transações. As regras de conta continuam usando `usuarios` e as verificações de `approval_status`; a senha local continua obrigatória.
- Authlib `1.9.11` foi verificada na release oficial publicada em 02/12/2026: requer Python `>=3.10` e declara `cryptography>=45.0.1` e `joserfc>=1.6.8`. O ambiente consultado usa Python 3.13.1. A versão será fixada no manifesto e sua API OIDC será testada isoladamente. A integração Flask padrão grava state/nonce/PKCE na sessão Flask; como a sessão atual é cookie assinado legível pelo cliente, a implementação usará APIs Authlib de cliente OIDC com transação persistente própria, não o armazenamento padrão em cookie.

### Authorization Code Flow com PKCE

1. A página inicia uma rota local de provedor permitido (`google` ou `microsoft`). `return_to` não é livre: aceitar somente destinos internos previamente enumerados.
2. O servidor gera `state`, `nonce` e `code_verifier` criptograficamente aleatórios; deriva `code_challenge = BASE64URL(SHA256(code_verifier))` e envia `code_challenge_method=S256`. Nunca aceitar `plain`.
3. Criar uma transação de curta duração (recomendação: até 10 minutos), vinculada ao navegador e ao provedor, com state de uso único, nonce e verificador. Consumir a transação atomicamente no callback. Não armazenar o verificador em texto claro no cookie Flask assinado: esse cookie é legível pelo cliente.
4. Usar `response_type=code`, URI de callback fixa e exata, descoberta do issuer e escopos mínimos. Não derivar a URI externa do cabeçalho `Host`.
5. No callback, consumir atomicamente a transação após validar state, vínculo de navegador, provedor, expiração e uso único, antes da troca do código. Respostas de cancelamento também validam e consomem state; não exibem `error_description` bruto.
6. Trocar o código usando o `code_verifier`. Authlib valida a assinatura com JWKS e allowlist explícito de `RS256`; validar também `iss`, `sub`, audience, `exp`, `iat`, `nbf` quando presente, `nonce` e `azp`. `iat`/`exp` são obrigatórios, numéricos e `iat` não pode estar no futuro além da tolerância. `aud` precisa ser exatamente o client ID configurado; se o provedor enviar múltiplas audiences, rejeitar salvo se todas as audiences extras tiverem sido explicitamente permitidas e `azp` for obrigatório e igual ao client ID. Tolerância para datas: no máximo 60 segundos. Não confiar apenas em decodificar o JWT.
7. Resolver exclusivamente por `issuer + subject`. Se a identidade estiver vinculada, buscar a conta local e aplicar as mesmas regras de estado, papel e sessão do login atual. Se não estiver vinculada, não criar conta nem associar por e-mail; orientar o usuário a manter o cadastro tradicional e vincular o provedor após autenticar a conta.
8. Não persistir ID, access ou refresh tokens: o produto só precisa autenticar. Não pedir `offline_access` nem manter tokens após o callback. Obter apenas as claims necessárias e descartar payloads não usados.

### Google

- Usar OpenID Connect e o documento de descoberta oficial do Google (`https://accounts.google.com/.well-known/openid-configuration`); comparar `iss` com o issuer declarado pela metadata, aceitando eventual alias somente se a documentação e a biblioteca escolhida o definirem explicitamente.
- O allowlist inicial de `iss` contém somente `https://accounts.google.com` e `accounts.google.com`, conforme documentação oficial; exigir também que o issuer da metadata seja o issuer HTTPS oficial. Não aceitar issuer arbitrário.
- Escopo inicial: `openid`; solicitar `email`/`profile` somente quando estritamente necessário. A implementação inicial não usa e-mail para login nem cadastro. `email_verified` não é chave de associação; `hd` não prova autorização para um tipo de conta nem substitui `iss + sub`.

### Microsoft — contas pessoais e organizacionais/escolares

- Registrar a aplicação para aceitar **contas em qualquer diretório organizacional e contas Microsoft pessoais**. Usar autoridade v2 `common` para iniciar autenticação; `organizations` excluiria contas pessoais e `consumers` excluiria contas corporativas/escolares.
- `common` é uma autoridade de descoberta/entrada, não o issuer final esperado de todos os tokens. Exigir `tid` como GUID; validar `iss` exatamente como `https://login.microsoftonline.com/{tid}/v2.0`. A metadata multi-tenant declara o template `https://login.microsoftonline.com/{tenantid}/v2.0`; o `issuer` da chave JWKS selecionada por `kid` deve corresponder a esse template e o token, após validação de assinatura, ao tenant específico. Não aceitar literalmente `common` no claim `iss`, nem aceitar issuer/chave de host arbitrário.
- O par `iss + sub` continua sendo a chave local; `tid`, `oid`, UPN, `preferred_username` e domínio não são a chave de login do Zenvix nem atribuem papel.
- Claims de e-mail podem faltar ou não estar verificadas. Não interpretar `preferred_username`/UPN como e-mail verificado. Não solicitar permissões de Microsoft Graph (`User.Read`) se as claims OIDC forem suficientes. Cadastro por Microsoft permanece bloqueado até verificação de contato pelo Zenvix.

### Sessão e callbacks

- Após autenticação válida, exigir `approval_status == 'Ativo'`; então estabelecer o contrato existente de sessão (`user_id`, tipo, estado e `auth_version`) e os redirecionamentos por papel. Limpar qualquer sessão prévia antes de criar a nova.
- Callbacks OIDC são GETs do provedor e não usam o token CSRF de formulário como substituto de `state`/`nonce`. Rotas de vincular/desvincular e início de vinculação em conta autenticada devem ser POST com o CSRF global atual.
- Nunca incluir código, token, state, nonce, verificador, claims completas ou segredo em URL interna, flash, log ou resposta de erro.

## 4. Modelo de dados proposto

DDL conceitual; adaptar tipos/DDL à tradução SQL SQLite/PostgreSQL existente e à migração versionada.

### `external_identities`

| Campo | Regra |
|---|---|
| `id` | Chave primária interna. |
| `usuario_id` | Obrigatório; FK para `usuarios(id)`, com `ON DELETE CASCADE` para exclusão física. |
| `provider` | Obrigatório; apenas `google` ou `microsoft`. |
| `issuer` | Obrigatório; issuer exato validado e configurado para o provedor. |
| `subject` | Obrigatório; valor exato de `sub`, sem normalização de caixa ou e-mail. |
| `created_at` | Obrigatório; data/hora de vínculo em UTC. |
| `last_used_at` | Data/hora da última autenticação OIDC bem-sucedida; nulo antes do primeiro login. |

Restrições e índices:

- `UNIQUE (issuer, subject)` impede que a mesma identidade pertença a duas contas, inclusive em corrida entre processos.
- Índice em `(usuario_id, provider)` para listar e validar métodos associados. Não criar unicidade `(usuario_id, provider)` se múltiplas identidades de um provedor forem permitidas.
- Não persistir e-mail do provedor por padrão. Se produto exigir exibição, armazenar somente como snapshot opcional, sem usá-lo para login/merge e com política de retenção.
- Em fechamento/anonimização de conta, remover/desativar identidades explicitamente na mesma transação; `ON DELETE CASCADE` não é disparado pelo fluxo atual, que preserva a linha de `usuarios`.

### `oidc_transactions` (temporária)

Para state/nonce/PKCE não ficarem na sessão cliente legível:

- Campos: `id`, `purpose` (`login`, `signup`, `link` ou `reauth`), `usuario_id` (obrigatório para `link`/`reauth`, nulo para `login`/`signup`), `provider`, `state_hash` (único), `nonce_hash`, `nonce_ciphertext`, `code_verifier_ciphertext`, `browser_binding_hash`, `auth_version` da conta vinculada, `redirect_key`, `created_at`, `expires_at` e `consumed_at`.
- A implementação inicial só cria propósitos `login` e `link`; `signup` e `reauth` ficam reservados, sem endpoint que os emita. State, nonce e vínculo do navegador são aleatórios; persistir hashes em vez dos valores brutos. Nonce e verificador PKCE ficam cifrados com Fernet e chave própria de secret manager; nunca registrar os valores.
- Consumo atômico e de uso único por `UPDATE ... WHERE consumed_at IS NULL AND expires_at > now`, conferindo exatamente uma linha afetada. Expurgo de expirados; nenhuma claim ou token de provedor na transação. `redirect_key` é uma opção interna permitida, nunca URL livre.
- A chave de criptografia não é a `SECRET_KEY` Flask. Ela deve ser configurada antes de habilitar o provedor; ausência ou formato inválido desabilita o fluxo com erro operacional explícito. Rotação deve preservar leitura de transações ainda válidas ou invalidá-las com segurança.
- A constante de validade será de 10 minutos. Callback exige o mesmo cookie de navegador e, em `link`, a mesma sessão ativa, `usuario_id` e `auth_version` que foram registrados no início.

### Auditoria de autenticação

Não foi localizada tabela central de auditoria de autenticação. Recomenda-se uma trilha estruturada para sucessos e mudanças de vínculo, e logs estruturados para falhas sem persistência excessiva:

- Campos mínimos sugeridos: `id`, `actor_user_id`/`subject_user_id` quando conhecidos, `provider`, `event_code`, `outcome`, `reason_code`, `correlation_id`, `created_at`.
- Registrar eventos como início/falha/sucesso de login, criação pendente/completa, vínculo/desvínculo, conflito de identidade, bloqueio por estado de conta e replay.
- Não registrar tokens, códigos, state, nonce, verificador, `sub`, claims completas, e-mail, CPF, documentos ou mensagem bruta do provedor. IP não deve ser registrado por padrão; qualquer retenção exige justificativa, proteção e prazo.
- A tabela e logs precisam de controle de acesso e retenção definidos; as ações de vínculo, desvínculo e encerramento devem ser auditáveis sem conservar identificadores externos após a exclusão, salvo obrigação formal de retenção.

### Migração e nulabilidade de `usuarios.senha`

`usuarios.senha` é `TEXT NOT NULL`; a implementação inicial **não altera** essa coluna e não cria contas sem senha. Isso evita migração de dados e mantém o login tradicional, a alteração de senha e a criação administrativa no contrato atual.

- `normalize_usuarios_schema()` roda somente em SQLite quando encontra colunas inesperadas e recria `usuarios` com `senha TEXT NOT NULL`; copia apenas colunas reconhecidas. `repair_usuarios_foreign_keys()` repara referências legadas, mas a inicialização também cria tabelas e altera colunas. Portanto, uma futura alteração de nulabilidade precisaria atualizar todas as definições de criação/reconstrução e validar cada caminho; editar apenas a tabela existente seria desfeito ou incompatível.
- Nesta entrega, a migração versão 1 é exclusivamente aditiva: cria `external_identities`, `oidc_transactions` e `schema_migrations`, sem reconstruir `usuarios`, mexer em hashes ou alterar restrições atuais. É compatível com SQLite e PostgreSQL pelo adaptador SQL existente e precisa ser idempotente.
- A migração será chamada pelo fluxo atual `init_db()`, como as outras estruturas persistentes do projeto. Antes de implantação, aplicar e validar em banco descartável de cada backend e planejar janela/backup. Não foi executada migração em banco local protegido nem real nesta tarefa.
- Não existe rollback que restaure ou altere `usuarios.senha`. A desativação dos provedores não apaga identidades; uma futura reversão de schema deve preservar as tabelas/linhas até decisão operacional. Não remover registros de identidade ou transações com restauração cega de snapshot.
- Se a política futura exigir contas sem senha, é necessária outra decisão e outra migração coordenada: revisar `CREATE TABLE`, `normalize_usuarios_schema()`, `repair_usuarios_foreign_keys()`, todos os usos de senha e a recuperação de conta; nenhum rollback poderá restaurar `NOT NULL` enquanto existir valor nulo.

## 5. Onboarding e regras de negócio

- O provedor autentica identidade, não cadastro Zenvix. O cadastro OIDC fica desabilitado porque hoje não há verificação de contato por e-mail nem recuperação independente. O usuário novo continua usando o cadastro tradicional, com senha local obrigatória.
- Vinculação só é permitida a uma conta existente e ativa após comprovação da senha local. Uma identidade desconhecida não cria usuário e não é anexada a cadastro de mesmo e-mail; a conta pode ser criada pelo fluxo tradicional e vinculada depois.
- Como cadastro externo não é criado, as regras tradicionais de tipo, documentos e aprovação permanecem sem alterações: cliente pode ficar `Ativo`; profissional/empresa exigem seus campos e documentos e ficam `Pendente` até aprovação.
- OIDC não aprova, suspende, remove nem reativa conta. Suspensão futura deve ser estado explicitamente definido; até lá, qualquer status diferente de `Ativo` não autentica.
- Conta existente com mesmo e-mail: nenhuma associação automática. Orientar de forma neutra a entrar pelo método já vinculado e, autenticado, vincular o provedor em área de segurança. Não revelar em telas/logs se determinado e-mail está cadastrado.
- E-mail externo ausente/não verificado ou alterado: uma identidade já vinculada continua identificável por `iss + sub`. Cadastro OIDC permanece indisponível até existir verificação de contato própria do Zenvix com token de uso único, expiração, limitação de tentativas e resposta anti-enumeração.
- Dados recebidos do provedor não substituem escolha de papel, documentos, telefone, CPF/CNPJ ou aprovação. Claims de tenant/domínio não dão privilégio.

### Verificação de contato (futura e bloqueadora para cadastro OIDC)

Antes de habilitar cadastro externo, o usuário deve fornecer um e-mail de contato e o Zenvix deve confirmar posse, salvo quando uma garantia formalmente aprovada do provedor satisfizer a política de contato. Para Microsoft, não presumir e-mail presente ou verificado.

- Gerar token aleatório criptograficamente seguro, armazenar somente seu hash, vinculado ao endereço normalizado e ao onboarding; expiração proposta de 15 minutos e consumo atômico de uso único.
- Limitar tentativas de confirmação (proposta: 5 por token), reenvio (proposta: intervalo mínimo de 60 segundos e limite diário por endereço) e emissão por origem, sem revelar se o e-mail já possui conta. Valores finais devem ser configurados e revisados contra abuso.
- Responder com mensagem/status genérico idêntico para endereço existente ou inexistente; invalidar tokens anteriores após reenvio e apagar/expurgar onboarding expirado.
- Não criar usuário `Ativo`, sessão ou identidade vinculada antes da confirmação do contato e conclusão das validações normais de cadastro. O mecanismo de envio/verificação não existe hoje e não será simulado nesta integração.

## 6. Vinculação, desvinculação e recuperação de acesso

### Vincular a conta existente

1. Exigir sessão ativa da conta Zenvix e CSRF.
2. Exigir a senha local atual, verificada com Werkzeug, no POST protegido por CSRF. A reautenticação OIDC recém-realizada não serve como prova da conta Zenvix. O callback precisa ocorrer em até 10 minutos e validar que `user_id`, `auth_version` e estado `Ativo` continuam iguais.
3. Iniciar transação persistente com `purpose=link`, vinculada ao `user_id`/`auth_version` da sessão; exigir vínculo ao mesmo navegador e exibir confirmação do provedor/identidade antes da gravação.
4. Validar token; não associar pelo e-mail. Inserir `external_identities`; conflito de unicidade não muda nenhuma conta.
5. Registrar auditoria e atualizar `last_used_at` somente em autenticação concluída.

### Desvincular

- **Indisponível na implementação inicial.** Apesar de a senha local continuar sendo método de acesso, não há recuperação de conta funcional. A regra exige método de acesso e recuperação independente; não se deve expor remoção até essa condição estar implementada e validada.
- Quando habilitado futuramente, exigir POST/CSRF, senha local recente, confirmação explícita e transação atômica; revogar sessões com `auth_version`, preservar a integridade de vínculos e auditar. Nenhum token de provedor é revogado se não for armazenado.

### Perda do provedor, senha e recuperação

- Usuário com outro método associado usa esse método. Não recuperar ou vincular conta apenas por igualdade de e-mail.
- Conta externa sem senha não é criada nem aceita. Todas as contas vinculáveis precisam manter senha local.
- A rota atual `/forgot-password` não oferece recuperação self-service. Por isso, não criar contas sem senha e não permitir desvinculação até que uma recuperação independente e segura seja implementada.
- Mudança de senha, recuperação, desvinculação por comprometimento e encerramento devem revogar sessões com `auth_version`. A autorização OIDC não substitui redefinição de senha local.

## 7. Matriz de cenários obrigatórios

Os registros citados são eventos propostos, não tabelas ou logs já existentes.

| # | Cenário | Comportamento e resposta | Auditoria/efeito esperado |
|---:|---|---|---|
| 1 | Primeiro login Google | Se `iss + sub` estiver vinculado, aplicar estado da conta e iniciar sessão; se não, recusar login e orientar cadastro tradicional seguido de vinculação. | `oidc.login.success` ou `oidc.identity.unmatched`; nunca procurar por e-mail para entrar. |
| 2 | Primeiro login Microsoft | Mesmo fluxo Google; validar issuer tenant-específico, `tid` e política `common`. | Evento equivalente com `provider=microsoft`; sem guardar claims completas. |
| 3 | Novo cadastro por provedor | Bloqueado na versão inicial até existir verificação Zenvix de contato e recuperação independente. Cadastro tradicional com senha permanece disponível. | `oidc.signup.blocked`; sem criar registro nem persistir identidade. |
| 4 | Usuário já tem conta local | OIDC não entra automaticamente. Orientar login local e vinculação autenticada. | `oidc.link.required`; resposta neutra. |
| 5 | Identidade já vinculada a outra conta | `UNIQUE(issuer,subject)` rejeita; não mesclar nem transferir. Resposta genérica de conflito. | `oidc.identity.conflict`; sem revelar titular. |
| 6 | E-mail externo igual ao local | Não vincular nem autenticar pela igualdade, mesmo `email_verified=true`. | `oidc.identity.unmatched`; orientar fluxo de conta existente sem confirmação de existência. |
| 7 | E-mail ausente/não verificado | Identidade já vinculada pode entrar. Novo cadastro fica bloqueado até verificação de contato. | `oidc.signup.blocked_email`; sem usar UPN/`preferred_username` como prova. |
| 8 | Usuário cancela autorização | Validar e consumir state; voltar à tela de origem com aviso não alarmante; não criar conta/sessão. | `oidc.authorization.cancelled`; sem registrar texto bruto do erro. |
| 9 | Usuário suspenso | Não criar sessão. Como `Suspenso` não foi localizado, definir estado formal antes de implementá-lo; até lá, só `Ativo` passa. | `oidc.login.denied_status`; mensagem segura, sem dados do provedor. |
| 10 | Usuário pendente de aprovação | Não criar sessão; informar que cadastro aguarda análise, sem permitir área autenticada. | `oidc.login.denied_status`; manter `Pendente`. |
| 11 | Profissional/empresa sem documentos | OIDC não inicia onboarding; encaminhar ao cadastro tradicional, que exige documentos e mantém aprovação. | `oidc.signup.blocked`; nenhum usuário ou documento criado pelo callback. |
| 12 | Falha de comunicação com provedor | Sem sessão/alteração de conta; erro genérico e opção de tentar novamente. Aplicar timeout e limite de tentativas. | `oidc.provider.failure` com categoria/correlation id, sem endpoint/segredo/token em bruto. |
| 13 | Token inválido/expirado/assinatura errada | Rejeitar sem consultar ou alterar identidade/conta; limpar transação. Não continuar com claims decodificadas. | `oidc.token.rejected` com reason code. |
| 14 | Callback repetido/replay | Transação já consumida/expirada é inválida; callback não cria sessão nem atualiza vínculo. | `oidc.callback.replay`; consumo deve ser atômico. |
| 15 | Desvinculação | Indisponível enquanto não houver recuperação de conta independente; nenhuma rota de remoção é exposta. | `oidc.unlink.blocked`; não alterar identidade nem `auth_version`. |
| 16 | Perda de acesso ao provedor | Usar outra identidade/senha associada. Sem alternativa, fluxo manual seguro ou recuperação futura; nunca localizar por e-mail apenas. | `account.recovery.started/completed/denied`, com retenção mínima. |
| 17 | Conta sem senha local | Não pode ser criada; cadastro e vínculo exigem conta local com senha. A coluna permanece `NOT NULL`. | `oidc.passwordless.blocked`; sem alterar schema ou credencial. |
| 18 | Alteração/recuperação de senha | Preservar o fluxo local e seus hashes. Para recuperação, não alegar suporte até implementar token/verificação; mudança incrementa versão de auth. | `auth.password.changed/reset`; nunca registrar hash ou token de reset. |
| 19 | Revogação de sessões | Comparação de `auth_version` continua protegendo HTTP e Socket.IO; mudanças sensíveis revogam cookies antigos. | `auth.sessions.revoked` com motivo e correlation id. |
| 20 | Encerramento de conta | Preservar anonimização/histórico existente; remover identidades externas e transações pendentes na mesma transação, incrementar versão e impedir login. | `account.closed`; não conservar `sub`/token no evento. |

Erros de protocolo devem encerrar com resposta genérica (página/redirect controlado ou 400/502/503 apropriado), sem stack trace ou conteúdo do provedor. Rate limit de callback/início pode responder 429. Nenhuma falha OIDC deve degradar para associação por e-mail.

## 8. Interface proposta

Não é uma solicitação de redesenho. Reutilizar os componentes e mensagens atuais:

- **Login:** tornar acionáveis os botões Google/Microsoft somente para provedores completamente configurados. Manter o formulário tradicional sem alteração. Identidade não vinculada recebe resposta neutra e orientação para cadastro tradicional/vinculação.
- **Cadastro:** manter o fluxo tradicional sem botões OIDC até que verificação de contato e recuperação independente sejam implementadas. Não preencher nem inferir campos do cadastro pelo provedor.
- **Vinculação:** área de segurança no perfil autenticado lista provedor e data do último uso; não exibe `sub`, token ou claim sensível. O início usa POST/CSRF e senha local. Desvinculação não é apresentada.
- **Carregamento:** botão mostra “Redirecionando para Google/Microsoft…” e impede duplo envio. Não revelar detalhes de rede.
- **Cancelamento:** “Autorização cancelada. Você pode tentar novamente ou continuar com e-mail e senha.”
- **Identidade não vinculada/conflito:** mensagem neutra indicando que o usuário pode entrar pelo método existente e vincular o provedor após autenticação.
- **Aprovação pendente:** manter a mensagem do fluxo atual de profissional/empresa e não criar sessão ativa.
- **Falha:** mensagem genérica e correlation id opcional não sensível para suporte; nunca mostrar `error_description` sem sanitização.
- **E-mail não verificado/ausente:** não afeta login de identidade já vinculada; novo cadastro OIDC fica bloqueado até verificação própria de contato pelo Zenvix.

## 9. Configuração e dependências

Configurações propostas; não existem atualmente:

| Nome sugerido | Uso |
|---|---|
| `GOOGLE_OIDC_CLIENT_ID` / `GOOGLE_OIDC_CLIENT_SECRET` | Credenciais do cliente Google por ambiente. |
| `MICROSOFT_OIDC_CLIENT_ID` / `MICROSOFT_OIDC_CLIENT_SECRET` | Credenciais do app Microsoft por ambiente. |
| `OIDC_PUBLIC_BASE_URL` | Origem HTTPS canônica usada para formar callbacks, nunca obtida de `Host`. |
| `OIDC_TRANSACTION_ENCRYPTION_KEY` | Chave Fernet separada, gerenciada por secret manager, para cifrar nonce e verificador PKCE temporários. |

- Registrar URI exata por ambiente, por exemplo `/auth/oidc/google/callback` e `/auth/oidc/microsoft/callback`; não usar curingas. Local, homologação e produção têm registros/segredos separados.
- Em produção exigir HTTPS, `SESSION_COOKIE_SECURE`, redirect URI exata, segredo forte e não definir `AUTHLIB_INSECURE_TRANSPORT`. Não registrar client secrets em repositório, logs ou mensagens.
- Authlib `1.9.11` é a versão verificada e deve ser fixada em `requirements.txt`. A release de 02/12/2026 requer Python `>=3.10`, `cryptography>=45.0.1` e `joserfc>=1.6.8`; o projeto declara Python 3.13 em ambiente local. A versão foi confirmada na metadata do PyPI e no código/documentação oficial dessa tag. A compatibilidade e APIs devem ser cobertas pelos testes isolados antes da habilitação.
- Authlib oferece `OpenIDMixin.parse_id_token()` com validação criptográfica, claims essenciais e leeway; restringir explicitamente a `RS256`, exigir `iat`, `exp`, `sub`, `iss`, `aud` e nonce, e aplicar checagens adicionais documentadas aqui. Não usar os helpers Flask que armazenam state/nonce/verifier na sessão assinada client-side.
- Discovery/JWKS devem usar URLs oficiais fixas, HTTPS, timeout e host allowlist. Atualizar JWKS em `kid` desconhecido no máximo uma vez por janela curta; nunca aceitar assinatura inválida como fallback.
- Escopo inicial: `openid` apenas. Sem `offline_access`, refresh tokens, e-mail para associação, ou permissões de Graph.

## 10. Matriz de testes planejados

Não executar contra bancos existentes. Usar provedor simulado, endpoints HTTP mockados, chaves/JWKS de teste e banco temporário isolado. `tests/conftest.py` já define ambiente `test`/SQLite e caminho temporário sob `tests/.zenvix-pytest-*`; qualquer nova fixture deve manter essa fronteira. Testes PostgreSQL, se necessários, usam instância descartável de CI, nunca a URL configurada para dados reais.

| Grupo | Casos planejados |
|---|---|
| Protocolo | state correto/incorreto/ausente; state expirado; nonce correto/incorreto; PKCE S256 e rejeição de `plain`; callback duplicado/replay; código expirado/reutilizado; cancelamento. |
| Validação JWT | assinatura inválida, `alg=none`, `kid` desconhecido, issuer/audience incorretos, `exp`/`nbf` inválidos, nonce divergente, `azp` inválido e rotação JWKS. |
| Microsoft | contas pessoais e organizacionais/escolares simuladas; `common` só como authority; `iss` e `tid` tenant-específicos válidos; tenant/issuer malformado ou host não permitido rejeitado. |
| Identidades | primeiro login sem vínculo, login por vínculo, subject duplicado, issuer+subject duplicado em corrida, mesmos e-mails com subjects diferentes, troca/ausência de e-mail sem troca de identidade. |
| Associação | tentativa de vínculo sem sessão, sem CSRF, sem reautenticação, identidade pertencente a outro usuário, e-mail igual a conta existente; confirmar que não há merge automático. |
| Cadastro | novo cliente; profissional/empresa sem documento; cadastro completo pendente; e-mail ausente/não verificado; falha entre insert da conta e identidade com rollback; papel nunca inferido do provedor. |
| Estado e sessão | Ativo entra; Pendente/Recusado/Removado e eventual Suspenso não entram; logout; incremento de `auth_version`; revogação em HTTP e Socket.IO; login tradicional sem regressão. |
| Senha | usuários locais preservam login/hash; usuário OIDC com senha nula falha genericamente no login local; definir senha após reautenticação; alteração/recovery revoga sessões; exclusão remove vínculos. |
| Operação | timeout/5xx do provedor, rate limit, destino externo em `return_to`, segredo ausente, redirect URI divergente, logs sem token/segredo/PII e transações expiradas expurgadas. |
| Migração | antes/depois de contagens, hashes e FKs; SQLite com tabela reconstruída e `foreign_key_check`; PostgreSQL em transação; migração repetida; rollback antes/depois de existir conta sem senha; falha não deixa schema parcialmente aplicado. |

Testes atuais encontrados incluem `tests/test_session_revocation.py`, `tests/test_corrective_security.py`, `tests/test_registration_ui.py`, `tests/test_registration_location.py` e `tests/test_sqlite_test_fixture.py`. Não foram executados nesta etapa.

## 11. Riscos e decisões pendentes

1. **Cadastro OIDC:** permanece bloqueado até implementar e validar verificação de contato com expiração, uso único, limite de tentativas, anti-enumeração e entrega confiável.
2. **Contas sem senha/desvinculação:** permanecem bloqueadas até implementar recuperação independente; login no Google/Microsoft não é mecanismo de recuperação.
3. **Migração aditiva:** `init_db()` roda durante inicialização. A migração precisa ter versão, ser idempotente e criar apenas tabelas novas nesta fase; nenhum schema ou dado real foi migrado durante a tarefa.
4. **Sessão client-side:** state/verifier não pode ir ao cookie assinado legível. Usar transações server-side, cifrar nonce/verifier e vincular ao navegador; manter comportamento seguro em múltiplos workers.
5. **Issuer multi-tenant Microsoft:** aceitar `common` apenas na descoberta e validar `tid` GUID, `iss` tenant-específico e issuer da chave de assinatura; testar identidades pessoais e organizacionais.
6. **Disponibilidade e rate limit:** limites atuais são do login tradicional e não cobrem necessariamente início/callback OIDC. Aplicar limitação sem permitir enumeração ou bloqueio fácil por conta.
7. **Auditoria e privacidade:** logs estruturados não devem conter tokens, códigos, state, nonce, verifier, `sub`, e-mail ou claims completas. Definir acesso e retenção antes da ativação em produção.
8. **Authlib:** `1.9.11` é tecnicamente candidata verificada; a integração customizada de transações precisa de testes e revisão de segurança; nenhum fluxo real com credenciais foi testado.
9. **Papéis/estados:** qualquer usuário diferente de `Ativo` deve falhar; formalizar eventual estado `Suspenso` e aprovação antes de alterar regras.

## 12. Plano de implementação por etapas

1. Fixar Authlib `1.9.11`; configurar client IDs/secrets, URL base HTTPS e chave Fernet fora do repositório, com URLs de callback exatas.
2. Aplicar a migração aditiva versionada em ambiente descartável SQLite/PostgreSQL; manter `usuarios.senha NOT NULL` e validar que inicialização/normalização preservam o schema.
3. Implementar transações server-side com propósito, state/nonce hashes, cifragem, binding de navegador, expiração e consumo atômico.
4. Implementar Authorization Code + PKCE S256, discovery oficial, validação completa de ID tokens Google/Microsoft e login apenas por vínculo existente.
5. Implementar vinculação de contas ativas por POST+CSRF e senha local recém-validada, com índice único, auditoria e conferência de `auth_version` no callback.
6. Ativar botões configurados no login e criar a área de métodos vinculados no perfil; manter cadastro OIDC e desvinculação indisponíveis.
7. Executar testes com provedor simulado e banco temporário, revisar logs e iniciar validação controlada de callbacks, TLS e políticas externas. Não habilitar em produção sem credenciais, revisão de segurança e plano de recuperação.

## 13. Critérios de aceitação

- Google e Microsoft só autenticam identidades existentes por ID token criptograficamente validado e par exato `issuer + subject`.
- E-mail igual nunca associa automaticamente, e mudança de e-mail não muda identidade ou e-mail Zenvix.
- Todas as regras de tipo, documentos, aprovação, suspensão, permissões e autorização existentes continuam sendo aplicadas.
- Conta pendente/não ativa nunca recebe sessão; conta ativa recebe o mesmo contrato de sessão e redirecionamento por tipo.
- Login e cadastro tradicionais permanecem funcionais; conta com senha nula falha localmente sem exceção ou mensagem distinta.
- Vinculação exige reautenticação pela senha local preexistente, confirmação, transação de uso único e revalidação da sessão. Cadastro OIDC, conta sem senha e desvinculação continuam desabilitados até os bloqueios de e-mail/recuperação serem resolvidos.
- State, nonce, PKCE S256, expiração, replay, issuer, audience, assinatura e redirect URI são testados com provedores simulados.
- Nenhum token, código, segredo, subject ou claim completa aparece em logs; nenhum token de provedor é persistido sem necessidade aprovada.
- Migração aditiva e versionada testada em SQLite/PostgreSQL temporários; `usuarios.senha` mantém `NOT NULL` e nenhuma conta/hash existente é modificado.
- Configuração ausente/incompleta mantém o provedor indisponível; desabilitar OIDC não apaga identidades nem quebra login tradicional.

## 14. Arquivos da implementação desta etapa

**Prováveis alterações em arquivos existentes:**

- `requirements.txt` — fixar a versão validada da biblioteca OIDC.
- `utils/db.py` — migração aditiva versionada SQLite/PostgreSQL, sem alterar `usuarios.senha`.
- `utils/app_init.py` e `routes/__init__.py` — configuração segura dos provedores e registro do blueprint.
- `routes/oidc.py` e `services/oidc_service.py` — início/callback, transações persistentes e validação OIDC.
- `templates/auth/login.html`, `templates/perfil.html` e novo template de métodos de autenticação — login configurado e vinculação com reautenticação local.
- `tests/test_oidc_auth.py` e testes direcionados de migração — mocks/JWKS de teste e banco temporário.
- `docs/README.md` e documentos técnicos relacionados — refletir o estado implementado sem declarar recurso bloqueado como disponível.

**Fora do escopo seguro desta implementação:** cadastro por provedor, verificação de e-mail e recuperação de conta, desvinculação, credenciais reais e validação do ambiente publicado. Esses recursos exigem infraestrutura e políticas não existentes; não serão simulados.

Não alterar `utils/security.py` é suficiente se CSRF global continuar cobrindo todos os POST; OIDC ainda precisa de validação própria de state/nonce no callback.

## 15. Referências oficiais

Consultadas em 07/12/2026; revisar novamente ao selecionar versões de biblioteca e registrar aplicativos:

- [Google OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect) e [documento de descoberta](https://accounts.google.com/.well-known/openid-configuration).
- [Microsoft identity platform: protocolo OpenID Connect](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc).
- [Microsoft identity platform: tipos de contas suportados](https://learn.microsoft.com/en-us/entra/identity-platform/v2-supported-account-types).
- [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html).
- [Authlib 1.9.11 — Flask client OIDC](https://github.com/authlib/authlib/blob/v1.9.11/docs/oauth2/client/web/flask.rst), [client HTTP Requests/OIDC](https://github.com/authlib/authlib/blob/v1.9.11/docs/oauth2/client/http/requests.rst), [código da validação de ID Token](https://github.com/authlib/authlib/blob/v1.9.11/authlib/integrations/base_client/sync_openid.py) e [metadados da release no PyPI](https://pypi.org/project/Authlib/1.9.11/).
