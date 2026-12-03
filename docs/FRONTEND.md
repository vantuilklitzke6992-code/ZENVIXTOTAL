# Frontend

## Renderização e estrutura

Flask/Jinja renderiza páginas no servidor. `templates/base.html`, layouts/components e templates por área compõem cabeçalho, mensagens flash, dashboards, formulários, serviços e chat. Há aliases/áreas sobrepostas em `templates/`; confirmar qual template cada rota renderiza antes de remover arquivos.

## Assets

CSS em `static/css/` (inclui `style.css`, `theme.css`, `design-system.css`, `public.css`), JavaScript principal em `static/js/main.js`, dados de localidades em `static/data/brazilian_locations.json` e service worker em `static/service-worker.js`. Cache de estáticos é desativado em desenvolvimento e longo em ambientes não locais; existe `ASSET_VERSION` fixo em `utils/app_init.py`.

## Segurança e comportamento

Jinja escapa valores por padrão; mensagens de chat devem ser inseridas como texto no DOM. Formulários mutáveis precisam incluir `_csrf_token`. A validação cliente auxilia UX, mas regras de perfil, permissão, localização e valor precisam seguir validadas no servidor.

## PWA e responsividade

Manifest, ícones e worker têm testes em `tests/test_pwa.py`. O teste verifica cache apenas de assets públicos. CSS/layout responsivo existe, mas não há evidência de auditoria visual em dispositivos reais ou acessibilidade WCAG completa.
