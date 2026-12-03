# Infraestrutura

## Execução

Aplicação inicia por `python app.py`; Flask-SocketIO é iniciado por `socketio.run` em `app.py` e escuta `0.0.0.0`, porta `PORT` ou 5000. Em ambiente local abre navegador. Debug padrão está ligado apenas em desenvolvimento; desligado em demais ambientes. O `async_mode` de Socket.IO é `threading` em desenvolvimento e automático nos demais; `eventlet` está listado nas dependências, então o backend de produção depende da seleção da biblioteca instalada.

## Contêiner

`Dockerfile` usa `python:3.14-slim`, instala `requirements.txt`, copia o repositório, define `APP_ENV=production`, cria diretórios de upload, executa como usuário não privilegiado `zenvix`, expõe 5000 e executa `python app.py`. Não há healthcheck Docker; a aplicação expõe `/healthz`. Não foi validado build da imagem nesta fase.

## CI/CD

`.github/workflows/deploy.yml` executa em push às branches `limpeza-tcc` e `correcoes-seguranca`; job de teste usa Python 3.14 e pytest. Jobs Docker e Render dependem do teste e são condicionados à branch `limpeza-tcc`. Publica tag `latest` Docker Hub e chama deploy hook por secret. O workflow não prova que segredos/serviços estejam configurados ou que o último deploy ocorreu.

## Estado e escala

SQLite local e `database.db` são adequados apenas aos usos locais previstos; ambientes protegidos exigem PostgreSQL. Presença Socket.IO reside em memória. Não foi localizado adapter distribuído, armazenamento central de sessão ou política de armazenamento de arquivos; deployment horizontal exige avaliação específica.

## Endurecimento Docker (03/12/2026)

`.dockerignore` exclui bancos SQLite, dumps, backups, `.env`, `instance/uploads_privados/` e artefatos locais. A imagem roda como usuario `zenvix`, com diretorios de upload necessarios criados com permissao de escrita. A rota publica `/healthz` verifica conectividade com o banco configurado. Conteudo real de imagens e configuracao operacional do Render nao foram inspecionados.
