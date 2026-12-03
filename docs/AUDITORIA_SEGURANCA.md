# Auditoria inicial de segurança — Zenvix Connect legado

## Escopo e limites

Este registro consolida a análise estática do código e as verificações passivas realizadas somente contra `http://127.0.0.1:5000/`. Não foram usados logins, sessões autenticadas ou identificadores de terceiros; não houve exploração, teste de carga, acesso ao Render, alteração de aplicação ou banco de dados. **Nenhuma exploração foi confirmada.** Os achados abaixo são hipóteses sustentadas por caminhos de código e permanecem pendentes de comprovação dinâmica em ambiente controlado.

## Auditoria inicial de cabeçalhos HTTP

Uma requisição GET sem autenticação à raiz local retornou HTTP 200. A resposta observada continha `Server: Werkzeug/3.1.8 Python/3.13.1` e `Content-Type: text/html; charset=utf-8`. Não foram encontrados nessa resposta `Content-Security-Policy`, `Strict-Transport-Security`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` nem `Permissions-Policy`.

A ausência desses cabeçalhos é um resultado da verificação inicial e, isoladamente, não comprova vulnerabilidade. A observação é limitada à resposta HTTP local daquele processo; não representa uma medição de produção. O script usado está em [`../scripts/teste_seguranca.py`](../scripts/teste_seguranca.py).

## Cookies, sessões e `SECRET_KEY`

### Configuração no código

Em [`../utils/app_init.py`](../utils/app_init.py), a aplicação carrega `.env` da raiz e define `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"` e `SESSION_COOKIE_SECURE=True` fora dos ambientes `development` e `test`. Não há configuração explícita de `SESSION_COOKIE_PATH`, `SESSION_COOKIE_DOMAIN`, `SESSION_COOKIE_MAX_AGE` ou `PERMANENT_SESSION_LIFETIME`, nem foi encontrado uso de `session.permanent`. Os padrões do Flask resultam, no comportamento observado, em cookie host-only, `Path=/` e sem `Max-Age`/`Expires`.

### Resposta local observada

A raiz local enviou um cookie chamado `session`; o valor foi redigido e não é reproduzido neste documento. Atributos observados: `HttpOnly=True`, `Secure` ausente, `SameSite=Lax`, `Path=/`, `Domain` não especificado, `Max-Age` ausente e `Expires` ausente. O cookie foi obtido em navegação anônima, sem enviar credenciais ou cookie anterior. A resposta local não prova a configuração do ambiente implantado.

### Proteção da chave

`SECRET_KEY` é obtida do ambiente após o carregamento de `.env`. Ambientes protegidos exigem valor não vazio; em desenvolvimento/teste, o código gera uma chave aleatória por processo quando não há valor configurado. O arquivo `.env` está ignorado pelo Git e não está rastreado. O valor real não foi lido nem registrado. O código não valida entropia/comprimento da chave fornecida nem comprova uso de secret manager; também não foi verificada a configuração efetiva do serviço remoto.

O Flask usa sessão assinada no cookie por padrão: a assinatura protege integridade, mas não cifra os dados. A aplicação guarda na sessão identificadores e metadados de conta, além do token CSRF. O `before_request` em [`../app.py`](../app.py) compara o usuário e `auth_version` com o banco; login limpa a sessão anterior e logout limpa a atual. Não houve teste autenticado desses fluxos.

## Autenticação, autorização e análise IDOR

O cadastro valida o tipo no servidor e só aceita `cliente`, `profissional` e `empresa`; não aceita `admin`. Cliente é criado ativo; profissional e empresa começam pendentes ([`../routes/auth.py`](../routes/auth.py)). O bootstrap administrativo é opt-in via `ADMIN_EMAIL` e `ADMIN_PASSWORD` ([`../utils/db.py`](../utils/db.py)).

O `before_request` de [`../app.py`](../app.py) valida que a conta existe, está `Ativo` e mantém o `auth_version` da sessão. Também sincroniza `session["user_type"]` com o tipo obtido do banco. Rotas de dashboard e mutação conferem o papel no backend. Rotas de recursos normalmente obtêm o usuário da sessão e comparam o ID com proprietário ou participante no banco.

Na análise estática, não foi encontrada evidência de que a alteração isolada de ID permita ler mensagens de conversa alheia ou acessar/alterar um serviço de outro participante: `/conversa/<conversation_id>` exige participação; chat de serviço exige que a pessoa seja cliente ou prestador associado; operações de disponibilidade e catálogo filtram pelo proprietário. Não houve tentativa dinâmica para confirmar esses controles.

## Achados da análise estática

Todos os achados a seguir têm estado **Pendente de comprovação dinâmica**. As classificações são preliminares, conforme a auditoria estática; não representam exploração confirmada.

### 1. Recusa administrativa sem restrição adequada do tipo de conta

- **Descrição:** `/admin/recusar-usuario/<user_id>` exige papel de administrador, mas após localizar o usuário não restringe o alvo a profissional/empresa nem impede alvo administrador. A rota de aprovação restringe o tipo, evidenciando diferença de validação.
- **Evidência:** [`../app.py`](../app.py), linhas 1489–1513 (checagem do admin, alvo e alteração de status); aprovação em linhas 1055–1074.
- **Risco indicado:** Médio, condicionado ao uso da operação.
- **Impacto potencial:** administrador poderia recusar cliente ou outro administrador, revogar sessões via `auth_version` e remover documentos do alvo. Isso não demonstra escalada de privilégio de uma conta comum; o endpoint exige admin.
- **Correção recomendada:** restringir no servidor os tipos e estados elegíveis, bloquear contas administrativas e validar a regra antes de remover documentos.
- **Estado:** Pendente de comprovação dinâmica.

### 2. Favoritos aceitam IDs de contas de qualquer tipo

- **Descrição:** `/favorito/<provider_id>/toggle` valida que o solicitante é cliente, mas não valida se o ID-alvo corresponde a profissional/empresa ativo. A consulta de favoritos não filtra tipo nem estado; o dashboard exibe nome, nome empresarial e especialidade.
- **Evidência:** [`../app.py`](../app.py), linhas 1223–1249 (mutação), 233–247 (consulta); [`../templates/dashboard_cliente.html`](../templates/dashboard_cliente.html), linhas 114–116 (campos exibidos).
- **Risco indicado:** Baixo a médio; exposição potencial limitada aos campos renderizados.
- **Impacto potencial:** uma conta cliente que conheça um ID pode associar conta não elegível a seus favoritos e visualizar os campos básicos renderizados, inclusive de conta não ativa, se preenchidos. A análise não identificou por esse caminho a renderização de senha, documentos ou CPF/CNPJ.
- **Correção recomendada:** validar que o alvo existe, é profissional/empresa e está ativo; retornar apenas os campos necessários ao componente de favoritos.
- **Estado:** Pendente de comprovação dinâmica.

### 3. Início de conversas com contas sem validação suficiente

- **Descrição:** `/conversar/<partner_id>` exige sessão e rejeita o próprio ID, mas aceita qualquer conta existente sem validar tipo ou estado. A lista de contatos usa filtro de contas aprovadas/ativas, mas a rota não reaplica esse filtro.
- **Evidência:** [`../app.py`](../app.py), linhas 630–668 (criação/recuperação da conversa); linhas 571–604 (filtro da lista de contatos).
- **Risco indicado:** Baixo/condicional.
- **Impacto potencial:** interação não prevista com contas pendentes, recusadas, removidas ou administrativas e possível enumeração de existência por IDs. A rota de leitura continua exigindo que o usuário seja participante; não foi encontrada evidência de acesso a conversas anteriores de terceiros.
- **Correção recomendada:** validar no endpoint os estados e tipos de destinatário permitidos, alinhando a regra com a lista de contatos e evitando respostas que facilitem enumeração.
- **Estado:** Pendente de comprovação dinâmica.

### 4. Recusa de serviços sem validação adequada do estado atual

- **Descrição:** `/servico/<service_id>/recusar` valida papel de prestador e titularidade do serviço, mas grava `Recusado` sem verificar estado atual nem transição permitida.
- **Evidência:** [`../app.py`](../app.py), linhas 1674–1697.
- **Risco indicado:** Médio para integridade do fluxo.
- **Impacto potencial:** o prestador associado poderia sobrescrever o estado de um serviço já aceito, em andamento ou concluído. O achado não indica acesso a serviço de outro usuário.
- **Correção recomendada:** permitir recusa somente nos estados elegíveis, aplicar a função central de transição de estado e rejeitar transições terminais/inválidas.
- **Estado:** Pendente de comprovação dinâmica.

### 5. Diretório de contatos com exposição de dados básicos

- **Descrição:** a consulta de contatos inclui todas as contas com aprovação `Ativo`/`Aprovado`, exceto o próprio solicitante, sem exigir relação prévia. Os dados retornados incluem nome, empresa, foto/logo, tipo e presença.
- **Evidência:** [`../app.py`](../app.py), linhas 571–604 (consulta e campos retornados); `/chat` usa essa função nas linhas 774–828.
- **Risco indicado:** Baixo, dependente da política de privacidade esperada.
- **Impacto potencial:** qualquer usuário autenticado pode ver dados básicos de diretório de outras contas ativas. A interface sugere que localizar usuários é funcionalidade pretendida; por isso, a análise não classifica o comportamento como vulnerabilidade confirmada sem decisão de política.
- **Correção recomendada:** confirmar a política do diretório; se a visibilidade ampla não for pretendida, limitar relações/consentimento e reduzir os campos retornados.
- **Estado:** Pendente de comprovação dinâmica.

## Recomendações gerais

1. Criar testes de autorização por papel e por objeto cobrindo IDs de outros usuários, serviços, conversas, documentos, disponibilidade e catálogos; usar apenas banco de teste e contas controladas.
2. Centralizar consultas e decisões de autorização por objeto para reduzir divergência entre o que a interface lista e o que os handlers aceitam.
3. Rever os quatro achados de mutação (recusa administrativa, favorito, início de conversa e recusa de serviço) com regras de negócio explícitas e validação sempre no servidor.
4. Confirmar em ambiente autorizado os atributos de cookie e a gestão de `SECRET_KEY`; não reutilizar cookies nem valores secretos em relatórios.
5. Definir formalmente quais dados básicos podem aparecer no diretório e nos favoritos.

## Conclusão

Este documento registra uma avaliação inicial, estática e passiva. Os cinco achados são itens para validação e correção; **nenhuma exploração foi realizada ou confirmada**. A resposta de cabeçalhos e cookies observada em localhost não certifica produção. Não houve commit de código da aplicação, alteração de banco ou teste contra o Render como parte da auditoria consolidada.
