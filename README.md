# QA Metrics Dashboard

> **New and recurring bugs from Jira, Azure DevOps, GitHub and Trello**  
> *Release: v2.0.0-beta.3 (em teste) · anterior: v1.0.0*

## 🎯 Visão Geral
O **QA Metrics Dashboard** é o espaço de trabalho do time de QA para os bugs que chegam de várias ferramentas (**Jira Cloud**, **GitHub Issues**, **Azure DevOps Boards** e **Trello**). A partir da data de criação e do histórico de status de cada ticket, a tela inicial responde a 3 perguntas:
1. **O que é novo:** quais bugs apareceram no período.
2. **O que voltou:** quais bugs são recorrentes, porque foram reabertos ou porque o time marcou como repetição de um problema anterior (label ou link de duplicata).
3. **Onde os problemas se concentram:** em quais epics, ou em outras partes do sistema, aparecem mais bugs novos e recorrentes.

As métricas executivas da v1.0.0 (MTTR e SLA, taxa de reabertura, pass rate, flakiness, escape rate e heatmap de severidade) saíram da tela. Elas continuam na API, junto com a ingestão de execuções de testes do CI, para o futuro relatório em PDF para a liderança.

A tela está descrita em [`docs/FEATURES.md`](docs/FEATURES.md), e o plano e as decisões em [`docs/BACKLOG.md`](docs/BACKLOG.md).

---

## 🧭 V1 (em teste como v2.0.0-beta.3)
Versão voltada ao time de QA e pensada para rodar num servidor interno. Ela sai como `v2.0.0` (a tag `v1.0.0` é o dashboard anterior). Para testar, siga o [guia do beta](docs/BETA-TESTING.md).
- [x] **Etapa 1, epic em cada ticket:** epic pai no Jira, hierarquia até o Epic no Azure DevOps, label no Trello e label ou milestone no GitHub. Cada conexão escolhe a origem (#13 a #15)
- [x] **Etapa 2, novo vs recorrente:** reabertos (pelo histórico de status) e repetidos (label ou link de duplicata), com métricas por período e por epic na API (#16)
- [x] **Etapa 3, nova tela inicial:** filtros, contadores, tendência semanal, epics com mais problemas e listas de tickets (#17)
- [x] **Etapa 4, limpeza:** sai o código das seções antigas, e os dados de demonstração ganham bugs repetidos e duplicados (#18)
- [ ] Conectores testados em contas reais: Jira Cloud e GitHub já testados (o teste do Jira achou o #25); Azure DevOps e Trello ficam para o beta
- [x] **Docker Compose no CI:** todo PR faz o build das imagens, sobe a stack e confere API, tela, proxy de conexões, reinício e banco vazio (#19)

---

## 🗺️ Roadmap de Entrega e Progresso (v1.0.0 Completo)

### Fase 0: Estrutura Base & Tooling
- [x] Criação da estrutura do repositório (`backend/`, `frontend/`, `docs/`)
- [x] Configuração de ambiente virtual (`.venv`) e empacotamento (`pyproject.toml`)
- [x] Configuração de suite de testes com `pytest`

### Fase 1a: Core de Domínio & Modelo de Dados
- [x] Enums de Domínio (`Severity` com cálculo de peso de risco, `IssueStatus`, `FoundIn`, `TestStatus`)
- [x] Modelos de Gestão de Defeitos em SQLAlchemy:
  - [x] `Module` (Taxonomia e Squads proprietárias)
  - [x] `Issue` (Defeitos normalizados)
  - [x] `IssueTransition` (Auditoria e fonte da verdade para MTTR e reaberturas)
- [x] Testes unitários e de integração (Roundtrip & constraints de unicidade)
- [x] Enums e Modelos de Telemetria de Testes:
  - [x] `TestStatus`
  - [x] `TestRun` (Execuções agregadas com garantia de idempotência)
  - [x] `TestCase` (Cenários individuais com hash SHA-256 determinístico)
  - [x] `TestAttempt` (Tentativas e retries de testes)
  - [x] `ScenarioAlias` (Rastreabilidade de testes renomeados)
- [x] Migrações com Alembic & Enforçamento de UTC

### Fase 1b: Gerador de Dados Sintéticos (Golden Dataset)
- [x] CLI para gerar dados simulados reprodutíveis (60 e 120 dias) com métricas conhecidas:
  - [x] Contrato determinístico com expectativas matemáticas imutáveis (`golden_dataset.py`)
  - [x] Gerador de módulos, defeitos, transições de status e telemetria de testes (`generator.py`)
  - [x] Comando executável via terminal (`python -m app.seeds.cli`)
  - [x] Testes unitários do gerador contra o gabarito com 100% de sucesso (`test_seeds.py`)

### Fase 2: Motor de Métricas & Lógica de Negócio (TDD)
- [x] Cálculo de MTTR (Primeira Resolução vs Lead Time Total) e Violações de SLA por Severidade
- [x] Idade de Defeitos em Aberto (P50/P90) com enforçamento de UTC
- [x] Reopen Rate baseado em coortes (`IssueTransition`) com denominação preservada
- [x] Escape Rate (Defeitos encontrados em produção)
- [x] Taxa de Passagem de Testes (First Attempt vs Final Pass)
- [x] Flakiness Index e Regra de Quarentena de Testes ("Hall of Shame")
- [x] Defect Risk Score & Densidade de Defeitos por Módulo (com Matriz Heatmap) *(risk score e densidade saíram na V1; o heatmap continua na API)*
- [x] 100% de cobertura de testes unitários nas métricas

### Fase 3: API REST (FastAPI), Métricas & Ingestão Idempotente
- [x] Endpoints analíticos para consumo do Frontend:
  - [x] `GET /api/metrics/kpis` (Linha executiva com MTTR, Reopen, Pass Rate, Flakiness, Escape Rate)
  - [x] `GET /api/metrics/heatmap` (Matriz Módulo x Severidade)
  - [x] `GET /api/metrics/quarantine` (Candidatos ao Hall of Shame de testes instáveis)
  - [x] `GET /api/metrics/issues` (Stream unificado de tickets e boards)
- [x] Endpoints de Ingestão de Telemetria com Idempotência Estrita:
  - [x] `POST /api/ingest/test-run` (Ingestão de relatórios de testes de CI/CD, detecção automática de flakiness e retries)
  - [x] `POST /api/ingest/issue` (Ingestão de bugs e tracking de transições de status)
- [x] Segurança de Ingestão via token no header `X-API-Key`
- [x] Tratamento de concorrência com `StaticPool` e supressão de warnings no pytest
- [x] 100% de cobertura em testes de API e integração

### Fase 4: Dashboard UI (Frontend)
- [x] Setup da aplicação Next.js (App Router, TypeScript, Tailwind CSS v4, Lucide Icons)
- [x] Cliente HTTP tipado (`src/lib/api.ts`) com busca paralela (`Promise.all`) e verificação de saúde da API
- [x] Linha de 6 KPIs Executivos (`KpiGrid.tsx` e `KpiCard.tsx`) com tamanho de amostra `(n)` e avaliação de SLA *(saiu na V1)*
- [x] Heatmap de Risco (`RiskHeatmap.tsx`): Matriz colorimétrica Severidade × Módulo *(saiu na V1)*
- [x] Tabela interativa de Quarentena ("Hall of Shame" em `QuarantineTable.tsx`) com isolamento em 1 clique *(saiu na V1)*
- [x] Explorador de Boards e Conector Interativo (`BoardExplorer.tsx`) para Jira Cloud, GitHub Issues e Azure DevOps
- [x] Filtro temporal dinâmico no cabeçalho (`Header.tsx` com janelas de 30, 60, 90 e 120 dias) *(saiu na V1; o período agora fica na linha de filtros da tela)*

### Fase 5: Integrações Reais & Alertas
- [x] Conectores e Adapters para Webhooks e APIs do **Jira Cloud**, **GitHub Issues** e **Azure DevOps Boards** (`app/integrations/connectors.py`)
- [x] Sincronização ativa de Boards (`POST /api/webhooks/sync/jira`, `POST /api/webhooks/sync/github`, `POST /api/webhooks/sync/azure-devops`)
- [x] Motor de Notificações e Alertas em formato **Slack Block Kit** (`app/integrations/alerts.py`):
  - [x] Alertas instantâneos de incidentes P1 (`PRODUCTION_CRITICAL_DEFECT`)
  - [x] Alertas de governança para violações de SLA (`SLA_BREACH`) e quarentena de testes instáveis (`FLAKY_QUARANTINE`)
- [x] Suite completa de testes de integração (`test_integrations.py` — 46 testes totais passando)

### Fase 6: Prontidão Open-Source & Containers
- [x] Licenciamento Open-Source (`LICENSE` — MIT)
- [x] Guia de contribuição e arquitetura (`Contributing.md`)
- [x] Containerização completa (`backend/Dockerfile`, `frontend/Dockerfile` e `docker-compose.yml` para execução com 1 comando)

---

## 🔌 Especificação da API REST

A API do backend fornece contratos tipados e documentados automaticamente pelo Swagger / OpenAPI:

| Método | Endpoint | Descrição | Autenticação |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Health check da API | Pública |
| `GET` | `/api/metrics/kpis` | Métricas executivas com janela configurável (`?window_days=60`). Sem tela; fica para o relatório em PDF | Pública |
| `GET` | `/api/metrics/heatmap` | Bugs por módulo e severidade (matriz). Sem tela; fica para o relatório em PDF | Pública |
| `GET` | `/api/metrics/quarantine` | Testes instáveis recomendados para quarentena (Hall of Shame). Sem tela; fica para o relatório em PDF | Pública |
| `GET` | `/api/metrics/issues` | Lista unificada de tickets (Jira, GitHub, Azure DevOps, Trello) | Pública |
| `GET` | `/api/metrics/recurrence` | Novos, recorrentes, duplicados e abertos no período, por semana e por epic (`?from=&to=&type=&connection_id=&module_id=`) | Pública |
| `GET` | `/api/metrics/recurrence/tickets` | Os tickets por trás de cada número (`?kind=` `new`, `recurring` ou `duplicate`), em páginas | Pública |
| `GET` | `/api/connectors` | Ferramentas suportadas, formulário de configuração e mapping padrão | Pública |
| `POST` | `/api/connectors/{tool}/preview` | Mostra como os tickets seriam mapeados, sem gravar | `X-API-Key` |
| `GET` `POST` | `/api/connections` | Conexões salvas (credenciais cifradas, nunca devolvidas) | `X-API-Key` |
| `GET` `PATCH` `DELETE` | `/api/connections/{id}` | Detalhe, edição (credencial vazia mantém a salva) e remoção | `X-API-Key` |
| `POST` | `/api/connections/{id}/preview` | Preview com as credenciais salvas e mudanças ainda não salvas | `X-API-Key` |
| `POST` | `/api/connections/{id}/sync` | Começa o sync em segundo plano (`202`); o resultado aparece em `last_sync`. `{"full": true}` busca tudo de novo | `X-API-Key` |
| `POST` `DELETE` | `/api/connections/{id}/webhook` | Liga o webhook da conexão (o segredo só aparece nesta resposta) ou desliga | `X-API-Key` |
| `POST` | `/api/webhooks/connections/{id}` | Webhook de uma conexão salva: assinatura do GitHub/Jira ou senha Basic do Azure DevOps, com o mapping do time | Segredo da conexão |
| `POST` | `/api/ingest/test-run` | Ingestão idempotente de relatórios de testes de CI/CD | `X-API-Key` |
| `POST` | `/api/ingest/issue` | Ingestão ou atualização de defeitos (contrato canônico) | `X-API-Key` |
| `POST` | `/api/webhooks/{github,jira,azure-devops}` | *Deprecated:* use o webhook da conexão (GitHub e Jira não conseguem mandar `X-API-Key`) | `X-API-Key` |
| `POST` | `/api/webhooks/sync/{jira,github,azure-devops}` | *Deprecated:* use `/api/connections` | `X-API-Key` |
| `POST` | `/api/webhooks/alerts/evaluate` | Avalia violações de SLA e quarentena e dispara alertas Slack | `X-API-Key` |

Documentação interativa disponível localmente em: `http://localhost:8000/docs`

---

## 🛠️ Stack Tecnológica

| Camada | Tecnologia | Propósito |
| :--- | :--- | :--- |
| **Backend** | Python 3.14+, FastAPI, SQLAlchemy 2.0, Pydantic v2 | API de ingestão de alta performance e tipagem forte |
| **Banco de Dados** | SQLite (Dev/Testes), DuckDB / PostgreSQL (Prod/Analytics) | Suporte a queries OLAP rápidas e persistência confiável |
| **Frontend** | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4, Lucide | Tela do time de QA: bugs novos e recorrentes |
| **Integrações** | Jira Cloud REST API, GitHub API, Azure DevOps WIQL, Trello API, Slack Block Kit | Automação de governança e resposta a incidentes |
| **Infra & Testes** | Docker Compose, Pytest, TestClient | TDD com Golden Dataset e deploy reproduzível |

---

## 🚀 Como Executar

### Opção 1: Execução Rápida com Docker Compose (1 Comando)
```powershell
docker compose up --build
```
- **Dashboard UI:** `http://localhost:3000`
- **API & Swagger Docs:** `http://localhost:8000/docs`

Os syncs rodam em segundo plano dentro do processo da API: rode o backend com um processo só (o padrão do Docker e do `uvicorn`), sem `--workers`. Se o servidor reiniciar no meio de um sync, a conexão mostra o sync como interrompido.

Cada conexão sincroniza sozinha no intervalo escolhido (padrão: 30 min; pode ser desligado). O sync automático busca só o que mudou desde o último; uma vez por dia, depois de mudar o mapping ou o filtro, e no botão "Full resync", busca tudo de novo. O sync completo marca como **removidos na origem** os tickets apagados na ferramenta ou que saíram do filtro da conexão: eles continuam no board, mas saem das métricas.

O frontend roda o build de produção do Next (`next build` + `next start`), sem hot reload: para desenvolver, use a Opção 2. A URL da API usada pelo navegador (`NEXT_PUBLIC_API_URL`) é gravada no build; se mudar, rode `docker compose build frontend`.

O banco e a chave que cifra as credenciais ficam no volume `qa_data`, então sobrevivem a rebuilds. A instalação começa vazia: abra o dashboard, clique em **Open Connections** e conecte sua ferramenta. Para conhecer a tela com dados de demonstração, suba com `SEED_DEMO_DATA=1 docker compose up --build` (eles só entram num banco vazio). Antes de usar fora da sua máquina, siga [Instalar num servidor interno](#instalar-num-servidor-interno).

Para conferir a stack de ponta a ponta, rode `bash scripts/compose-smoke.sh` (precisa de Docker, `curl` e `jq`; no Windows, pelo Git Bash ou WSL). Ele faz o build, sobe tudo num projeto à parte (`qa-metrics-smoke`), testa API, tela, proxy de conexões, CORS, reinício e banco vazio, e apaga o que criou no final. Não mexe numa instalação que já exista (ignora o `.env` da pasta), mas precisa das portas 8000 e 3000 livres. O CI roda o mesmo script em todo PR (job "Docker Compose").

#### Instalar num servidor interno
Num servidor, as pessoas abrem o dashboard pelo nome ou IP da máquina (ex.: `http://qa-server:3000`), e o navegador busca as métricas direto na API (`http://qa-server:8000`). Por isso, três valores mudam. Crie um arquivo `.env` na pasta do projeto, ao lado do `docker-compose.yml` (ele fica fora do git):

```ini
# Endereço da API visto pelo navegador (fica gravado no build do frontend)
NEXT_PUBLIC_API_URL=http://qa-server:8000
# Endereço do dashboard, que a API aceita (CORS)
CORS_ORIGINS=http://qa-server:3000
# Chave longa e aleatória, só deste servidor (ex.: openssl rand -hex 32)
INGEST_API_KEY=troque-por-uma-chave-longa
```

Depois suba tudo em segundo plano:

```bash
docker compose up -d --build
```

- **Rede:** as portas 3000 e 8000 precisam estar abertas para as máquinas que vão usar o dashboard. Não há login, então deixe o dashboard só na rede interna.
- **Reinício:** os containers voltam sozinhos quando o Docker ou o servidor reiniciam.
- **Mudou o endereço:** atualize o `.env` e rode `docker compose up -d --build` de novo, porque a URL da API fica gravada no build do frontend.
- **Nova versão:** `git pull` (ou `git checkout` da tag nova) e `docker compose up -d --build`. Os dados ficam no volume.
- **Backup:** o banco e a chave que cifra os tokens ficam no volume `qa_data`. Guarde os dois juntos: sem a chave, os tokens precisam ser digitados de novo.

  ```bash
  docker compose exec backend python -c "import sqlite3; sqlite3.connect('/data/qa_metrics.db').backup(sqlite3.connect('/data/backup.db'))"
  docker compose cp backend:/data/backup.db ./qa_metrics-backup.db
  docker compose cp backend:/data/connection_secret.key ./connection_secret-backup.key
  ```
- **Webhooks:** só funcionam se a ferramenta alcançar o servidor. Sem isso, o sync automático (a cada 30 min, por padrão) mantém os dados em dia.

---

### Opção 2: Execução Local para Desenvolvimento

#### 1. Backend (Terminal 1)
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Aplicar as migrations (o banco começa vazio; conecte sua ferramenta pela tela)
python -m app.db.migrate
# (opcional, dados de demonstração num banco vazio: python -m app.seeds.cli --if-empty)

# Rodar a suíte completa de testes
pytest -v

# Iniciar o servidor da API na porta 8000
uvicorn app.main:app --reload --port 8000
```

#### 2. Frontend (Terminal 2)
```powershell
cd frontend
npm install
# Chave usada pelo servidor do Next para falar com a API (nunca vai para o navegador)
Set-Content .env.local "INGEST_API_KEY=qa-secret-token"
npm run dev
```

Acesse o dashboard em: `http://localhost:3000`

#### Variáveis de ambiente

| Variável | Onde | Padrão | Para quê |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | backend | `sqlite:///qa_metrics.db` | Banco de dados |
| `INGEST_API_KEY` | backend **e** frontend (servidor) | `qa-secret-token` no backend; sem padrão no frontend | Protege ingestão, webhooks e conexões. Use o mesmo valor nos dois |
| `CONNECTION_SECRET_KEY` | backend | — | Chave Fernet que cifra as credenciais salvas. Sem ela, uma chave é gerada em `CONNECTION_SECRET_KEY_FILE` |
| `CONNECTION_SECRET_KEY_FILE` | backend | `.connection_secret.key` | Onde a chave gerada fica. Faça backup junto com o banco: sem ela, as credenciais precisam ser digitadas de novo |
| `CORS_ORIGINS` | backend | `http://localhost:3000` | Origens que podem chamar a API pelo navegador (separadas por vírgula). Num servidor, o endereço do dashboard |
| `NEXT_PUBLIC_API_URL` | frontend (navegador) | `http://localhost:8000` | URL da API para as métricas. Gravada no build (no Docker: argumento de build) |
| `BACKEND_URL` | frontend (servidor) | `NEXT_PUBLIC_API_URL` | URL da API vista pelo servidor do Next (no Docker: `http://backend:8000`) |
| `SYNC_MAX_TICKETS` | backend | `5000` | Máximo de tickets por sync de uma conexão |
| `SYNC_SCHEDULER` | backend | `1` | `0` desliga o sync automático no servidor inteiro (o "Sync now" continua) |
| `CONNECTOR_ALLOWED_HOSTS` | backend | — | Servidores internos que os conectores podem acessar (hosts, IPs ou CIDR, separados por vírgula). Endereços privados e locais são recusados por padrão |
| `SEED_DEMO_DATA` | Docker | `0` | `1` carrega dados de demonstração na subida, só quando o banco está vazio |

---

## 📄 Licença
Distribuído sob a licença **MIT**. Veja [`LICENSE`](LICENSE) para mais informações.
