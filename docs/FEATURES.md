# QA Metrics Dashboard — Features

> As of 2026-12-28: `v2.0.0-beta.3`, with the Jira login fix (#25) and D10, epics don't count as tickets (#27).
> Screenshots were taken from the running app. The home screen uses the demo dataset plus the recurrence test dataset (the SHOP and PAY tickets); the connection screens use a local fake Jira. No real Jira, GitHub, Azure DevOps or Trello account was used.

## At a glance

| Area | What it does | Where |
|------|--------------|-------|
| New and recurring bugs | Counters, weekly trend, epics with the most problems and ticket lists, filtered by period, team, type and epic | Home screen |
| Live defect board | Latest tickets from every connected tool in one list | Home screen |
| Connections | Connect Jira, GitHub, Azure DevOps or Trello; choose where the epic comes from and how repeats are marked; preview the mapping; sync | Board → Connections |
| Automatic sync | Each connection syncs on its own schedule, fetching only what changed | Connections |
| Webhooks | Tools push ticket changes as they happen | Connections → webhook icon |
| Removed at source | Tickets deleted in the tool stay visible but leave the metrics | Board and Connections |
| Ingestion API | CI sends test runs; any system can send tickets | API only |
| Slack alerts | Critical bug in production; SLA breaches; flaky tests | API only |
| Executive KPIs | MTTR, reopen rate, pass rate, flakiness, escape rate, heatmap and quarantine, kept for the PDF report | API only |
| Release gate engine | Go / no-go rules for a release | Code only, no endpoint or screen yet |

---

## 1. Home screen

### 1.1 Filters and counters

![Home screen](screenshots/01-home.png)

- **Header:** API status (online/offline) and Refresh, which reloads the whole screen. The screen also reloads on its own after an automatic sync or a webhook.
- **Filters:** one row above everything. Every number and list on the screen follows them, except the board.
  - **Period:** the last 7, 30 (default) or 90 days, or a custom range of up to 366 days. Dates are in UTC.
  - **Team:** all teams or one connection. Hidden when there are no connections.
  - **Type:** Bugs (default), Stories, Tasks, Other types or All types.
  - **Epic:** select an epic in "Where problems concentrate". An "Epic: name ×" chip appears in the filter row to clear it.
- **Counters:**

| Counter | Meaning |
|---------|---------|
| New | Created in the period and not recurring |
| Recurring | Reopened or repeated in the period, with the split between the two |
| Open now | Open or in progress right now, whatever the period |
| Duplicate reports | Copies of a bug that was still open: the same problem reported twice, counted apart |

Clicking New, Recurring or Duplicate reports opens that list below.

### 1.2 Weekly trend and where problems concentrate

Both are in the screenshot above.

- **New and recurring per week:** stacked bars, Monday to Sunday. Weeks cut by the period are marked "partial". Hovering over or focusing a bar shows its numbers, and "Show table" shows them all as a table.
- **Where problems concentrate:** the epics (or other areas) with the most new and recurring tickets come first, with their open tickets. It shows the top 8, then "Show all". The name links to the epic in the tool; when two epics share a name, the team appears next to it. "No epic" groups the tickets without one. An epic itself doesn't count as a ticket (D10): it only groups the tickets under it.

### 1.3 Ticket lists

![Ticket lists](screenshots/02-ticket-lists.png)

Tabs for Recurring, New and Duplicate reports, most recent first, 50 at a time with "Show more". The **Why** column says why a ticket is in the list: reopened (and how many times), a repeat of an earlier ticket (linked when that ticket is in the dashboard), the repeat label, or a copy of a ticket that was still open. The New tab shows the severity instead.

### 1.4 How a ticket counts as recurring

- **Reopened:** it came back from Resolved or Closed, according to the status history imported from the tool. It counts on the reopen date.
- **Repeated:** the team marked it as a repeat of an earlier problem, with a repeat label (`recurring` by default) or a "Duplicate" link (Jira, Azure DevOps). It counts on the date it was created. Labels and link types are set per connection.
- **Duplicate report:** a duplicate of a bug that was still open when the copy was created. It is neither new nor recurring. A ticket with the repeat label always counts as repeated.
- **Part of the system:** the epic by default. Each connection can take it from another source instead, such as a component, the Area Path, a milestone or a label. Trello has no epics, so it uses labels.

There is no automatic matching of similar tickets: a repeat counts only when the team marks it.

### 1.5 Empty screen

![Empty screen](screenshots/03-empty-state.png)

Until a tool brings in tickets, the numbers give way to "No tickets yet" and a shortcut that opens Connections. The board below shows only its header and **Connections** button until there are tickets.

### 1.6 Live defect board

![Live defect board](screenshots/05-board.png)

The 25 most recent tickets from every tool: source tool and project, key (links to the ticket in the tool), title, type, assignee, epic or area, severity, status and environment. The filters above don't apply here.

---

## 2. Connections

Opened with the **Connections** button on the board, or **Open Connections** on the empty screen.

### 2.1 Connect a tool

![Connect a tool](screenshots/06-connect-a-tool.png)

- Four tools: **Jira Cloud, GitHub Issues, Azure DevOps Boards, Trello**. The form for each tool comes from the server, so new tools appear automatically.
- Credentials are encrypted on the server and never sent back to the browser.
- **Automatic sync:** off, every 15 min, 30 min (default), hour, 6 hours, or once a day.
- **Part of the system and repeats:** where the epic comes from, the repeat labels (tags in Azure DevOps) and, for Jira and Azure DevOps, the duplicate link types. The connection screenshots are from before these settings, so they don't show them yet.

### 2.2 Mapping preview

![Mapping preview](screenshots/07-mapping-preview.png)

Before saving, the preview reads up to 50 tickets and shows how they'll be counted: how many are bugs, and which status in the tool becomes Open, In Progress, Resolved or Closed. Unmapped statuses get a warning. The team can change a status right there (here "Ready for QA" → Resolved); the choice is saved with the connection and used by every sync. The preview also lists the parts of the system found and how many tickets are marked as repeats.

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

**Metrics API**
- `GET /api/metrics/recurrence` and `GET /api/metrics/recurrence/tickets`: the numbers and lists behind the home screen.
- The executive KPI, heatmap and quarantine endpoints no longer have a screen. They stay for the PDF report.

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
- **Internal server:** a `.env` file sets the API address, the dashboard address (CORS) and the key. Containers restart on their own. The README has the steps, the ports to open and a backup command.
- Every PR builds the Docker images, starts the stack and checks the API, the screen, the connections proxy, a restart and an empty start (`scripts/compose-smoke.sh`). The same script can check a server before installing: it uses its own project name and stops if ports 8000 or 3000 are busy.
- Database migrations run on startup. A new install starts empty, so the first screen asks to connect a tool. Demo data is opt-in (`SEED_DEMO_DATA=1`) and only loads into an empty database; it includes reopened, repeated and duplicate bugs, so every part of the home screen has something to show.

---

## 4. API documentation

![API documentation](screenshots/14-api-docs.png)

Interactive docs at `/docs` on the API (`http://localhost:8000/docs`).

---

## 5. Known limitations

- No login: anyone who can open the dashboard can manage connections.
- Connectors are tested against fakes built from each tool's documentation, not against real accounts yet. The v2.0.0 beta outside test ([BETA-TESTING.md](BETA-TESTING.md)) is the first check against real accounts.
- The home screen filters one team at a time and doesn't compare with the previous period.
- Repeats count only when the team marks them; similar tickets aren't matched automatically.
- The board shows the latest 25 tickets, without filters.
