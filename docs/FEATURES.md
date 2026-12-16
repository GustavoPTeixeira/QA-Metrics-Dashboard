# QA Metrics Dashboard — Features

> As of 2026-12-14, branch `m2-reliable-sync` (not merged into `main` yet).
> Screenshots were taken from the running app with the demo dataset, plus a local fake Jira for the connection screens. No real Jira, GitHub, Azure DevOps or Trello account was used.

## At a glance

| Area | What it does | Where |
|------|--------------|-------|
| Executive KPIs | 6 quality metrics over a 30/60/90/120-day window | Dashboard |
| Defect risk heatmap | Defects per module and severity | Dashboard |
| Flaky test quarantine | Tests that fail randomly, with a quarantine suggestion | Dashboard |
| Live defect board | Latest tickets from every connected tool in one list | Dashboard |
| Connections | Connect Jira, GitHub, Azure DevOps or Trello; preview the mapping; sync | Dashboard → Connections |
| Automatic sync | Each connection syncs on its own schedule, fetching only what changed | Connections |
| Webhooks | Tools push ticket changes as they happen | Connections → webhook icon |
| Removed at source | Tickets deleted in the tool stay visible but leave the metrics | Board and Connections |
| Ingestion API | CI sends test runs; any system can send tickets | API only |
| Slack alerts | Critical bug in production; SLA breaches; flaky tests | API only |
| Release gate engine | Go / no-go rules for a release | Code only, no endpoint or screen yet |

---

## 1. Dashboard

### 1.1 Header and KPIs

![Dashboard overview](screenshots/01-dashboard-overview.png)

- **Header:** API status (online/offline), time window (30, 60, 90 or 120 days) and refresh.
- **KPI cards** — each shows the value, its target and the sample size (`n=`):

| Card | Meaning |
|------|---------|
| MTTR (Sev1 / Sev2) | Mean time to resolve critical and high bugs, against the SLA (4h / 24h), with the number of breaches |
| Cohort reopen rate | Share of resolved bugs that were reopened |
| Test suite pass rate | Final and first-attempt pass rate of the test runs |
| Flakiness index | Share of test executions that passed only after a retry; tests in quarantine |
| Production escape rate | Share of bugs found in production |
| Active open defects | Bugs open or in progress right now |

Defect metrics count bugs only (not stories or tasks) and leave out tickets removed at the source.

### 1.2 Defect risk heatmap

![Defect risk heatmap](screenshots/03-risk-heatmap.png)

Bugs in the selected window per module and severity, so the riskiest areas stand out.

### 1.3 Flakiness "Hall of Shame"

![Flaky test quarantine](screenshots/04-quarantine.png)

Test scenarios above 10% flakiness over at least 10 runs, with module and squad.
**Limitation:** "Isolate in CI" only changes the screen; it isn't saved and doesn't reach the CI (backlog item).

### 1.4 Live defect board

![Live defect board](screenshots/05-board.png)

The 25 most recent tickets from every tool: source tool and project, key (links to the ticket in the tool), title, type, assignee, module, severity, status and environment. No filters yet (planned for M3).

---

## 2. Connections

Opened with the **Connections** button on the board.

### 2.1 Connect a tool

![Connect a tool](screenshots/06-connect-a-tool.png)

- Four tools: **Jira Cloud, GitHub Issues, Azure DevOps Boards, Trello**. The form for each tool comes from the server, so new tools appear automatically.
- Credentials are encrypted on the server and never sent back to the browser.
- **Automatic sync:** off, every 15 min, 30 min (default), hour, 6 hours, or once a day.

### 2.2 Mapping preview

![Mapping preview](screenshots/07-mapping-preview.png)

Before saving, the preview reads up to 50 tickets and shows how they'll be counted: how many are bugs, and which status in the tool becomes Open, In Progress, Resolved or Closed. Unmapped statuses get a warning. The team can change a status right there (here "Ready for QA" → Resolved); the choice is saved with the connection and used by every sync.

### 2.3 Connection list and sync status

![Connection after the first sync](screenshots/08-connections-after-sync.png)

- **Sync now** runs in the background; the row shows "Syncing..." and then the result.
- **Full resync** fetches everything again with the full status history.
- The row shows the last sync (full or only changes), the automatic sync interval and the next run.
- Imports bring each ticket's real status history from the tool, so MTTR and reopens are right from the first import.

### 2.4 Webhooks

![Webhook setup](screenshots/09-webhook.png)

Each connection gets its own webhook URL and secret (shown once; can be replaced or turned off), with setup steps for the tool. Calls are verified with the tool's own signature (GitHub, Jira) or password (Azure DevOps) and use the connection's mapping. Delete events mark the ticket as removed. Trello webhooks aren't supported yet.
*The secret in the screenshot belongs to a throwaway local demo database.*

### 2.5 Edit a connection

![Edit connection](screenshots/10-edit-connection.png)

Saved credentials show as "Saved - leave blank to keep". Changing the mapping or the filter makes the next sync a full one, so the change reaches every ticket.

### 2.6 Tickets removed at the source

![Removed at source](screenshots/13-removed-at-source-board.png)

Here SHOP-104 was deleted in Jira and a Full resync ran. The ticket stays on the board, dimmed with a **Removed at source** badge, and is left out of every metric. The connection shows "1 removed at source". If the ticket comes back, the mark is removed. For safety, nothing is marked when a sync stopped at its ticket limit or the tool returned no tickets at all.

---

## 3. Behind the scenes (no screen)

**Automatic sync**
- Runs inside the API process, at most 2 syncs at a time.
- Fetches only tickets changed since the last sync; a full sync runs on the first sync, once a day, after mapping or filter changes, and on Full resync.
- `SYNC_SCHEDULER=0` turns it off for the whole server.

**Ingestion API**
- `POST /api/ingest/test-run`: CI sends test results; the same run sent twice is stored once.
- `POST /api/ingest/issue`: any system can send a ticket.

**Slack alerts**
- Instant alert when an open critical bug is found in production (once per new ticket or status change, not on every edit).
- `POST /api/webhooks/alerts/evaluate`: alerts for SLA breaches and flaky tests to quarantine.

**Release gate engine** (code only)
- 5 rules: open critical production bugs, SLA breaches, final pass rate ≥ 98%, flakiness ≤ 5%, escape rate ≤ 15%.
- Result: READY, WARNING or BLOCKED, plus a 0–100 score.
- Not exposed by the API or the screen yet; it waits on decisions D1–D5 in the backlog.

**Security**
- Credentials encrypted with a key from `CONNECTION_SECRET_KEY` (or a generated key file).
- The API key never reaches the browser: the frontend server adds it.
- Connectors refuse private and local addresses unless allowed in `CONNECTOR_ALLOWED_HOSTS`.
- CORS limited to `CORS_ORIGINS`.

**Operations**
- `docker compose up --build` starts everything; data lives in a volume.
- Database migrations run on startup; demo data only loads into an empty database.

---

## 4. API documentation

![API documentation](screenshots/14-api-docs.png)

Interactive docs at `/docs` on the API (`http://localhost:8000/docs`).

---

## 5. Known limitations

- No login: anyone who can open the dashboard can manage connections.
- Connectors are tested against fakes built from each tool's documentation, not against real accounts yet.
- The board and KPIs don't reload after an automatic sync until the page is reloaded.
- "Isolate in CI" is screen-only.
- The board shows the latest 25 tickets, without filters.
