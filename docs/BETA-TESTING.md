# Testing the v2.0.0 beta

Thanks for helping test **QA Metrics Dashboard**. It shows the bugs coming from Jira, Azure DevOps, GitHub and Trello on one screen: which ones are new, which ones came back (reopened or marked as a repeat), and which epics they concentrate in.

What we need from you: run it on your machine, connect **one of your own tools**, and tell us what worked and what didn't. It takes about 30 minutes.

Everything runs on your machine. Your token is stored there, encrypted, and is only sent to your tool's own API.

## What you need

- **Docker:** Docker Desktop (Windows or macOS) or Docker Engine with the Compose plugin (Linux).
- **Git**, or download the code as a zip from the [release page](https://github.com/GustavoPTeixeira/QA-Metrics-Dashboard/releases/tag/v2.0.0-beta.3).
- **Ports 3000 and 8000** free.
- **An account** in Jira Cloud, Azure DevOps, GitHub or Trello, with a project or board that has some bugs, and a **read-only token** (step 2).

## 1. Start the dashboard

```bash
git clone https://github.com/GustavoPTeixeira/QA-Metrics-Dashboard.git
cd QA-Metrics-Dashboard
git checkout v2.0.0-beta.3
docker compose up --build
```

With the zip: unzip it and run `docker compose up --build` in that folder.

The first build takes a few minutes. When the logs stop scrolling, open **http://localhost:3000**. You should see **No tickets yet** and an **Open Connections** button.

**Already running an earlier beta?** With git, in the same folder:

```bash
git fetch --tags
git checkout v2.0.0-beta.3
docker compose up --build
```

Your connections and tickets are kept, and the next sync of each connection is a full one. With the zip, the new folder has a new name, so Docker starts a new, empty database: connect your tool again.

## 2. Create a read-only token

### Jira Cloud

- **The form asks for:** Jira URL (`https://your-company.atlassian.net`), Atlassian email, API token, Project key (the prefix of the ticket keys, like `SHOP` in `SHOP-123`) and an optional JQL filter.
- **Token:** go to [id.atlassian.com → API tokens](https://id.atlassian.com/manage-profile/security/api-tokens) and choose **Create API token** (the option without scopes). The token can read whatever your account can read.
- **If the preview says Jira didn't accept the email and API token:** use the email of the Atlassian account that created the token, and a token made with **Create API token**. Tokens made with **Create API token with scopes** don't work here.
- Only Jira Cloud (`*.atlassian.net`) is supported. Jira Server and Data Center are not.

### Azure DevOps

- **The form asks for:** Organization URL (`https://dev.azure.com/your-org`), Project and Personal access token.
- **Token:** in Azure DevOps, **User settings → Personal access tokens → New Token**, then **Scopes: Custom defined → Work Items: Read**.
- Azure DevOps Server on your own network needs `CONNECTOR_ALLOWED_HOSTS` (see the README).

### GitHub

- **The form asks for:** Repository (`owner/repository`) and a Personal access token, which is optional for public repositories.
- **Token:** **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**. Give it access to that repository only, with **Issues: Read-only**.
- Without a token, GitHub allows 60 requests per hour. That is enough for a small repository.

### Trello

- **The form asks for:** Board URL or ID, API key and Token.
- **Key and token:**
  1. Go to [trello.com/power-ups/admin](https://trello.com/power-ups/admin) and create a Power-Up for your workspace.
  2. In its **API key** tab, generate a new API key.
  3. Next to the key, follow the **Token** link and allow access, then copy the token.

## 3. Connect your tool

1. Click **Open Connections** and pick your tool's tab.
2. Fill in the form. There are three settings you can leave as they are:
   - **Part of the system from:** where the epic comes from.
   - **Repeat labels:** the label your team puts on a bug that came back (default `recurring`).
   - **Duplicate link types:** Jira and Azure DevOps only.
3. Click **Preview mapping**. It reads up to 50 tickets and shows:
   - how many are bugs;
   - which status in your tool becomes Open, In Progress, Resolved or Closed. Fix any status marked with a warning;
   - the epics it found.
4. Click **Save and sync**. The sync runs in the background, and the home screen fills in.

## 4. What to try

- [ ] The counters (**New**, **Recurring**, **Open now**, **Duplicate reports**) match what you know about the project. Click one to see its tickets.
- [ ] **New and recurring per week** and **Where problems concentrate** make sense.
- [ ] The filters at the top: period, team, epic or area, and ticket type. Bugs are shown by default; pick **All types** to see the rest. Epics themselves don't count as tickets: they group the tickets under them.
- [ ] Reopen a closed bug in your tool, then click **Sync now** in Connections. It should show up as recurring (reopened).
- [ ] Put your repeat label on a bug, or link it as a duplicate (in Jira: **Link work item → duplicates**, not a web link). After **Sync now**, it should count as a repeat if the original bug was already fixed, or as a duplicate report if it was still open.
- [ ] Edit the connection: change how a status is mapped, save, and check the numbers.
- [ ] Delete a test bug in your tool (or move it out of the JQL filter), then click **Full resync**. It should stay on the board marked **Removed at source**, out of the numbers.
- [ ] Stop with `Ctrl+C` and start again with `docker compose up`. Your connection and tickets should still be there.

## 5. Tell us what happened

Open an issue with the [**Beta feedback** form](https://github.com/GustavoPTeixeira/QA-Metrics-Dashboard/issues/new?template=beta-feedback.yml). It needs a GitHub account. Tell us:

- what you did;
- what you expected;
- what happened, with a screenshot if you can.

The server logs help a lot:

```bash
docker compose logs backend --tail 200
```

**Never paste a token.** The logs don't contain tokens, but read them before sending. Ticket titles from your tool may be confidential, so blur them in screenshots if needed.

## Known limitations of this beta

- **No login:** anyone who can open the dashboard sees every ticket and can manage connections. Run it on your machine or a private network only.
- **Webhooks:** they need a URL your tool can reach, so on your own machine they won't work. Use the automatic sync (every 30 minutes by default) or **Sync now**. Trello webhooks aren't supported.
- **Real accounts:** Jira Cloud and GitHub have been checked against real accounts. Azure DevOps and Trello have only been tested against fakes built from their documentation, so if you use one of them, your test is one of the first.
- **Repeats:** they count only when your team marks them, with a label or a duplicate link.
- **Board:** it shows the latest 25 tickets, without filters.

## When you're done

- `docker compose down` stops everything and keeps your data.
- `docker compose down -v` also deletes the database and the saved tokens.
- Revoke the token in your tool.
