# Testes

## Suite encontrada

Os testes usam pytest e fixtures em `tests/conftest.py`. Categorias incluem proteção de configuração e conexão do banco (`test_database_protection.py`), fluxo de serviço (`test_service_flow.py`), chat (`test_chat_consolidation.py`), uploads privados (`test_private_uploads.py`), localização/registro, esquema de categorias, SQL PostgreSQL, performance de consulta e PWA.

## O que a evidência permite afirmar

Existem casos automatizados para cenários específicos, incluindo isolamento de configuração SQLite/PostgreSQL, tradução SQL, participantes de chat, algumas transições e upload/remoção. Isso não demonstra cobertura completa, execução bem-sucedida nesta revisão, compatibilidade total de PostgreSQL nem segurança global.

## Execução local

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:APP_ENV = 'test'
$env:SECRET_KEY = 'test-secret-key'
$env:SOCKET_ALLOWED_ORIGINS = 'http://localhost'
python -m pytest
```

Os testes podem interagir com bancos temporários/locais segundo fixtures. Não apontar `DATABASE_URL` de produção. A suíte foi executada na fase corretiva conforme resultado abaixo.

## Testes da modernizacao (03/12/2026)

Foi adicionado `tests/test_corrective_security.py`, cobrindo estados de conta e sessao, CSRF e metodos HTTP, limites de login, eventos Socket.IO, exclusao/rollback de arquivos, estados/valores de servico, elegibilidade, presenca por SID e concorrencia SQLite.

Execucao completa: `python -m pytest -q -p no:cacheprovider tests` — **156 passed**. A suite inclui os testes de uploads e exclusao. PostgreSQL/Neon, build Docker e o workflow hospedado nao foram exercitados. A suite nao constitui certificacao de seguranca ou prontidao de producao.
