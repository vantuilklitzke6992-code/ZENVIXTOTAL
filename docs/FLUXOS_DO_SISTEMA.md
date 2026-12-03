# Fluxos do sistema

## Cadastro

```mermaid
flowchart TD
 A[Formulário com CSRF] --> B{Tipo e campos válidos?}
 B -- não --> C[Mensagem e retorno ao formulário]
 B -- sim --> D{Tipo de conta}
 D -- cliente --> E[Hash de senha; estado Ativo]
 D -- profissional/empresa --> F[Validar comprovante; estado Pendente]
 E --> G[Persistir usuário e dados]
 F --> G
 G --> H[Guardar bytes de documento privado, se aplicável]
 H --> I{Cliente?}
 I -- sim --> J[Limpar sessão, autenticar e abrir dashboard]
 I -- não --> K[Solicitar login após aprovação]
```

Implementação: `routes/auth.py`. Documentos privados são lidos/validados e inseridos como BLOB no banco. Foto de perfil/logo é escrita em `static/uploads` antes do insert/commit do usuário; uma falha posterior pode deixar arquivo órfão. Essa escrita em disco não participa da transação do banco.

## Serviço e conclusão

1. Cliente solicita serviço para prestador aprovado.
2. Participantes conversam via serviço e podem propor valor.
3. Aceitação da proposta atualiza valor e estado da proposta.
4. Rotas autorizam transições conforme status e papel.
5. O profissional avança o serviço para `Aguardando confirmação`. Cada participante confirma pela rota própria; uma confirmação deixa o serviço aguardando e ambas concluem. A rota de atualização de status rejeita definir `Concluído` diretamente.
6. Cancelamento segue rota separada e requer motivo.

Os estados textuais legados e suas normalizações estão em `app.py`; o gatilho está em `utils/db.py`. `Recusado` é estado terminal explícito, `Negociando` é reconhecido pela máquina e pela consulta de serviços ativos, e estados desconhecidos são rejeitados. Ao modificar fluxo, manter alinhamento entre helper Python, trigger, templates e testes `test_service_flow.py`.

## Administração e exclusão

Operador admin consulta painel, aprova/rejeita cadastro e abre documento pela rota protegida. Solicitação de exclusão é processada em rota administrativa; helpers removem dados privados/arquivos elegíveis. A política de backups e exclusão de cópias externas é operacional e não demonstrada.

## Erros e validação

Falhas de formulário usam `flash` e redirect; rotas frequentemente retornam 403/404 para recurso ausente ou acesso não permitido. Erros de upload acima de `MAX_CONTENT_LENGTH` são tratados por handler. Há handling específico de porta ocupada ao iniciar. Não há contrato uniforme de erro JSON para API pública.

## Alteracoes de fluxo (03/12/2026)

- Encerrar sessao agora e POST com token CSRF. Iniciar conversa tambem e POST. Abrir uma conversa por GET nao altera recibos de leitura; o cliente Socket.IO autorizado envia a confirmacao, validada no servidor.
- Conta pendente, recusada, removida ou com sessao antiga e redirecionada ao login antes de acessar rotas privadas.
- Solicitacao de exclusao processada revoga sessoes, remove documentos e imagens de perfil/logo e anonimiza identificadores diretos; relacoes e historicos permanecem vinculados ao registro anonimizado.
