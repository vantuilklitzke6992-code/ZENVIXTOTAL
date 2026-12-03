# Regras de negócio observadas

As regras abaixo são comportamentos encontrados no código atual, sobretudo em `app.py`, `routes/auth.py` e `utils/db.py`. Uma implementação existente não implica decisão de produto formalmente aprovada.

## Cadastro e publicação

- Tipos aceitos: cliente, profissional e empresa; `admin` é criado por configuração ou gestão existente.
- Cadastro está restrito à cidade definida por `INITIAL_REGISTRATION_CITY` em `routes/auth.py` (atualmente determinada no código; confirmar mudança antes de ampliar cobertura).
- Cliente precisa de nome, e-mail, senha/confirmacão, estado, cidade e telefone; inicia ativo e recebe sessão.
- Profissional exige documento, CPF, especialidade, bio e dados de contato; empresa exige comprovante, CNPJ e nome empresarial. Ambos aguardam aprovação.
- Status exatamente `Ativo` e exigido para autenticacao, listagens/perfis, disponibilidade, catalogo empresarial e solicitacao. Status nulo nao concede aprovacao.
- A rota de solicitação recusa contas do tipo `cliente` e exige status ativo, mas não restringe o tipo do alvo aos tipos `profissional` ou `empresa`; a lista pública de prestadores, por sua vez, filtra esses dois tipos. É possível que a rota direta aceite conta ativa de outro tipo, como admin.
- `approval_status` nulo nao concede autenticacao nem elegibilidade; contas sem aprovacao explicita ficam fora das listagens e nao recebem solicitacoes.

## Serviços e valores

- Cliente solicita serviço para um prestador; o serviço associa `cliente_id` e `profissional_id`.
- Há estados legados e normalização em `normalize_service_status`, `calculate_service_effective_status`, `service_is_transition_allowed` e rotas de transição em `app.py`.
- A rota `/servico/<id>/confirmar-conclusao` registra as flags dos participantes; quando ambas sao verdadeiras, o servico conclui. `/atualizar-status` nao aceita `Concluído` diretamente: o prestador avanca para `Aguardando confirmacao` e a conclusao depende das confirmacoes.
- Cancelamento tem restrições por estado e exige motivo na rota.
- Propostas de valor ficam em `servico_propostas_valor`, registram proponente/estado e só alteram valor do serviço após aceite do outro participante. Não se deve inferir validade jurídica ou cobrança financeira: não há processamento de pagamento documentado.

### Estados observados dos serviços

`Pendente` pode permanecer, ser aceito, recusado pelo prestador ou cancelado; `Negociando` pode ser aceito, recusado ou cancelado; `Aceito` pode avancar a `Em andamento` ou ser cancelado; `Em andamento` avanca a `Aguardando confirmação` ou pode ser cancelado; `Aguardando confirmação` conclui apenas apos as duas confirmacoes ou pode ser cancelado. `Concluído`, `Recusado` e `Cancelado` sao terminais; estado desconhecido e rejeitado.

A rota `/servico/<id>/recusar` permite recusa apenas em `Pendente` ou `Negociando`. `Recusado` e terminal; `Negociando` e reconhecido pela maquina e pela verificacao de solicitacao ativa. Estados desconhecidos sao rejeitados.

## Avaliações e interação

A avaliação associa cliente, profissional e serviço. Há validações na rota para elegibilidade e duplicidade (`user_has_reviewed_service`). Favoritos associam cliente e profissional. O serviço inclui conversas diretas e chat do serviço, com controles de participação.

## Administração e conta

Admin aprova/rejeita cadastros, visualiza documentos privados, modera/remove usuarios, gerencia categorias e processa solicitacoes de exclusao. Exclusao processada revoga sessoes, anonimiza campos diretos, substitui o hash da senha e remove documentos/imagens; registros relacionais/historicos sao preservados pendentes de decisao de retencao.

## Dados relacionais adicionais

Categorias múltiplas, disponibilidade, catálogo de empresa, convites e vínculos empresa-profissional, bloqueios, denúncias e histórico de mensagem existem no esquema. O grau de exposição na interface e regras finais desses recursos deve ser confirmado nas rotas específicas antes de alteração do produto.

## Regras consolidadas apos correcao (03/12/2026)

Apenas profissional ou empresa explicitamente `Ativo` pode aparecer como prestador elegivel, cadastrar disponibilidade/catalogo ou receber solicitacao. Status nulo nao significa aprovado. A solicitacao duplicada considera `Pendente`, `Aceito`, `Em andamento`, `Aguardando confirmacao` e `Negociando`.

A maquina de estados reconhece estados conhecidos e rejeita desconhecidos. Recusado e terminal; conclusao nao pode ser definida diretamente pela rota de atualizacao: exige o fluxo de confirmacao dos participantes. A validacao de valor trata campo opcional vazio como ausente, rejeita valor negativo, nao finito e acima de R$ 999.999.999,99, e arredonda a duas casas antes de gravar. O esquema ainda usa REAL; precisao decimal persistente nao esta garantida.
