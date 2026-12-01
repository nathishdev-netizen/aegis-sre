# gmail-ops: a read-only agent team for the Gmail MS and agent

Ask a question about any email in plain language, such as *"why didn't thread X
get a reply?"* or *"is it showing in the UI?"*. A team of AI agents on the
server works out the answer from the logs, the live system, the deployed code
and the Destiin UI app, and replies with evidence.

- **Where you use it:** claude.ai/code in any browser, or the Code tab in the
  Claude mobile app.
- **Where it runs:** on the server, as Claude Code in Remote Control mode,
  signed in with one personal Claude Max account.
- **What it changes:** nothing. Every tool is read-only, and the Gmail agent
  and Gmail MS are not modified, restarted, or aware of it.

> **One user only.** It runs on a personal Claude Max subscription. Don't
> share access or put it behind a shared bot. A team-wide version would need
> an API key.

---

## Contents

1. [How it works](#1-how-it-works)
2. [What is where](#2-what-is-where)
3. [Safety model](#3-safety-model)
4. [Setup from scratch](#4-setup-from-scratch)
5. [Daily use](#5-daily-use)
6. [Operations](#6-operations)
7. [Troubleshooting](#7-troubleshooting)
8. [Known gaps and next steps](#8-known-gaps-and-next-steps)

---

## 1. How it works

### The pieces

```
 BROWSER / PHONE              ANTHROPIC                    SERVER (EC2)
 claude.ai/code  ◄── chat ──► relays messages ◄── HTTPS ── Claude Code, in tmux
 (the screen)                 + runs the model   (server    "claude remote-control"
                              (Claude Max)       calls out)      │
                                                                 ▼
                                    ~/gmail-ops  (the workspace: copy of this folder)
                                      CLAUDE.md ............ the lead agent's playbook
                                      .claude/agents/*.md .. the 4 specialists
                                      .claude/settings.json  permissions + browser guard hook
                                      .mcp.json ............ which tool servers to start
                                      bin/code ............. read-only code reader
                                                                 │ starts on demand
                         ┌───────────────────────────────────────┴──────────────┐
                         ▼                                                      ▼
            aegis-gmail-mcp (Aegis tools)                       aegis-ui-browser (headless Chromium)
              reads /var/log/aegis-feeds/*.log                    signed in to the Destiin UI app
              GET → MS    127.0.0.1:8090/gmail                    https://cbt-destiin-new-fe.vercel.app
              GET → agent 127.0.0.1:8087/emailagent/v1
```

- **The browser is only a screen.** Your messages go to Anthropic, which
  passes them to the Claude Code session on the server. All the work (tools,
  logs, code, browser) happens on the server.
- **No inbound port is needed.** The server makes the outbound connection.

### The team

```
you ──► lead (CLAUDE.md)
          ├─ logs-investigator ─► Aegis: one email's log lines across MS + agent, verdicts, incidents
          ├─ system-state      ─► MS + agent read-only APIs: mailboxes, queues, workers, threads, handovers
          ├─ code-reader       ─► ./bin/code: the code at the commit actually deployed
          └─ email-inspector   ─► the Destiin UI app in a signed-in browser; renders reply emails
```

| Specialist | Answers | Tools |
|---|---|---|
| `logs-investigator` | what happened, when, in which service | Aegis: `get_run`, `get_run_verdicts`, `list_incidents`, `get_incident`, `query_incident_history`, `aegis_overview`, `get_flow_spec` |
| `system-state` | where an email is now; mailbox and worker health | `ms_mailboxes`, `ms_mailbox`, `ms_pending_deliveries`, `ms_failed_deliveries`, `ms_quarantined`, `ms_workers`, `ms_thread_conversation`, `agent_action_queue`, `agent_action_item` |
| `code-reader` | why the code did it (`file:line` at the deployed commit) | `./bin/code deployed / ls / grep / show / log / blame` |
| `email-inspector` | what a person sees: whether it's listed in the UI, whether there's a draft, what status it shows; what the reply looks like | browser: navigate, snapshot, find, click, type, screenshot |

The Destiin UI app as the inspector sees it: **My Bookings** (`/requests`,
with a Hotel/Flight switch and tabs Open Requests · Offer Pending · Offer Sent ·
Approved · Past Bookings · Cancelled, plus a "Search requests" box) and
**Automation Query** (`/automation`, with tabs Needs Resolution · Manual
Handover · DSR). Reports, Settings and Help are placeholders. Hotel requests
carry a TBR number and flight requests don't. A request card shows a "Pending
draft replies" icon when drafts are waiting.

### One question, step by step

*"Why didn't thread 1a1eab0503cb817b get a reply?"*

1. **The lead plans.** It needs what happened (logs) and where things stand now
   (system state). Those two are independent, so it starts both at once.
2. **logs-investigator** calls `get_run("1a1eab05…")`. Aegis has already
   grouped every log line for this email from both services, keyed on
   `gmail_message_id` / `gmail_thread_id`.
   - Example result: *13:31:59 agent CRM create TR → 500; 13:32:00
     inbound_processed outcome=handover*.
3. **system-state**, at the same time, calls `ms_thread_conversation` and
   `agent_action_queue`.
   - Example result: *1 inbound, 0 replies; handover item AQ-0412 pending*.
4. **code-reader** now knows which step to look at. It runs
   `./bin/code deployed agent`, then `grep` and `show` at that commit.
   - Example result: *client.py:142, any CRM 5xx → handover (intended)*.
5. **email-inspector** is sent only if the question is about what people see
   (*is it in the UI, is there a draft*).
6. **The lead cross-checks.** If the logs and the live state disagree (for
   example, logs say "replied" but no reply is stored), it flags a **hollow**
   run and digs further. Otherwise it answers with: the result, a timeline,
   why, the next step and its owner, and the evidence.

### How logs reach Aegis

```
cbt-gmail       ─► journald ─► aegis-journal-feed@cbt-gmail       ─► /var/log/aegis-feeds/cbt-gmail.log       ┐
cbt-gmail-agent ─► journald ─► aegis-journal-feed@cbt-gmail-agent ─► /var/log/aegis-feeds/cbt-gmail-agent.log ┤
                                                                                                              ▼
                               aegis-gmail-mcp reads both as one pipeline and groups lines into runs by
                               AEGIS_RUN_KEYS=gmail_message_id,gmail_thread_id ("one email = one run")
```

The feeds only read the journal. The Gmail services don't know they exist.

---

## 2. What is where

### In this repo (`examples/gmail-ops/`)

| Path | What it is |
|---|---|
| `CLAUDE.md` | The lead's playbook: team, investigation steps, email flow, answer format |
| `.claude/agents/*.md` | The four specialists: their job, tools and rules |
| `.claude/settings.json` | Allowed and denied tools, plus the browser-guard hook |
| `.claude/hooks/browser-guard` | Refuses any browser URL outside the UI app's origin |
| `.mcp.json` | Starts `aegis` (`aegis-gmail-mcp`) and `playwright` (`aegis-ui-browser`) |
| `bin/code` | Read-only code reader over the deployed checkouts |
| `server/aegis-gmail-mcp` | Launcher for the Aegis MCP tools |
| `server/aegis-journal-feed`, `aegis-journal-feed@.service`, `logrotate-aegis-feeds` | The journal → file feeds and their rotation |
| `server/install-ui-browser` | Installs Playwright MCP and Chromium into `~/.aegis-browser` |
| `server/aegis-ui-login`, `ui-login.mjs` | Sign in to the UI app and save the session (no AI involved) |
| `server/aegis-ui-browser` | Launcher for the browser tool, loading the saved session |
| `../http-tools.gmail.json` | The 9 read-only HTTP tools (GET only) |

Related Aegis code: `aegis/mcp_server.py` (the MCP server and `get_run`),
`aegis/l1_ingestion/http_tools.py` (the GET-only HTTP toolbox), and
`aegis/l2_normalization/tracelinker.py` (`AEGIS_RUN_KEYS`).

### On the server (ip-172-31-9-73, **stage**)

| Path | What it is | Owner / mode |
|---|---|---|
| `/opt/aegis` | Aegis checkout, branch `feat/gmail-ops-team` of `Nandhakishorett/Aegis-logging`, pulled with a read-only deploy key | root |
| `/opt/aegis/.venv` | Aegis's Python | root |
| `~/gmail-ops` | The workspace Claude Code runs in, an `rsync` copy of `/opt/aegis/examples/gmail-ops` | ubuntu |
| `/usr/local/bin/aegis-gmail-mcp`, `aegis-ui-browser`, `aegis-ui-login`, `aegis-journal-feed` | Launchers | root, 755 |
| `/etc/aegis/http-tools.json` | Copy of `examples/http-tools.gmail.json` | root, 644 |
| `/etc/aegis/mcp.env` | `GMAIL_MS_ADMIN_KEY`, `GMAIL_MS_AGENT_KEY`, built from the MS `.env` | ubuntu, **600** |
| `/etc/aegis/ui.env` | `UI_URL`, `UI_EMAIL`, `UI_PASSWORD` for the UI app | ubuntu, **600** |
| `~/.aegis-browser/` | Playwright MCP, `ui-login.mjs`, `ui-state.json` (the saved session, 600), `out/` (screenshots) | ubuntu, 700 |
| `~/.cache/ms-playwright/` | Chromium (~320 MB) | ubuntu |
| `~/.local/bin/claude`, `~/.local/share/claude` | Claude Code (~400 MB) | ubuntu |
| `~/.claude/` | Claude Code login and session history | ubuntu |
| `/var/log/aegis-feeds/*.log` | Journal copies, rotated daily (7 kept, 200 MB max) | root |
| `/var/lib/aegis-feeds/*.cursor` | Where each feed left off | root |
| tmux session `gmail-ops` | Runs `claude remote-control --name gmail-ops` | ubuntu |

The services being watched (read, never changed):

| Service | Unit | Port | Deployed checkout |
|---|---|---|---|
| Gmail MS | `cbt-gmail` | 8090 (`/gmail`) | `/opt/cbt/GMAIL_MS` (branch `dev`) |
| Gmail agent | `cbt-gmail-agent` | **8087** (`/emailagent/v1`). The unit's `--bind` overrides `PORT` in `.env` | `/opt/cbt/GMAIL_MULTI_DESTINATION/GMAIL_AGENT` (branch `multi-destination`) |

Separately, the Aegis web UI runs as `aegis.service` on 127.0.0.1:3020 and is
served at https://olahive.com/aegis/. The team doesn't need it.

---

## 3. Safety model

| Layer | What stops a change |
|---|---|
| HTTP tools | `http_tools.py` accepts **GET only**: a config with any other method fails to load. Only declared query params are sent, and `fixed_query` (e.g. `page_size=20`) can't be overridden. `GET /admin/diag/agent` is left out on purpose because it POSTs to the agent. |
| Secrets | API keys are read from `/etc/aegis/mcp.env` (600) and scrubbed from tool output. All tools mask personal data except the two mailbox tools, which show only the company's own inbox addresses (no tokens). |
| Code reader | git read commands only (`rev-parse`, `ls-tree`, `grep`, `show`, `log`, `blame`). It never checks out, fetches or writes. Revisions and paths are checked against strict patterns before git runs. |
| Claude Code permissions | `Edit`, `Write`, `git commit/push/reset/checkout` are denied, as are the browser tools that run JS, upload files, confirm dialogs, or read cookies, storage or network traffic. |
| Browser | `browser-guard` refuses any URL outside the UI app's origin (only `data:text/html` and `about:blank` are also allowed). The inspector may search, filter and open items, and is told never to send, approve, save or delete. **Use a view-only UI account if the app offers one.** |
| UI password | Only `aegis-ui-login` reads it. The model gets a saved session, never the password, and can't read the session token back out. |
| Network | No inbound port. Claude Code connects out to Anthropic, and the tools call only `127.0.0.1` and the UI app. |
| Gmail services | Not modified, restarted or reconfigured. The journal feeds only read. |
| Code fixes (4.8) | The only write. It needs the senior's Approve click and pushes one new `aegis/fix-*` branch. It never merges, never touches `main` and never touches the deployed checkout. A clone-side hook refuses any other ref. |

Note that conversation transcripts are stored by Anthropic, as for any
claude.ai chat.

---

## 4. Setup from scratch

Run everything as **ubuntu**, not root, unless a line says `sudo`. Each part
ends with a check.

### 4.1 Aegis and the tools

```bash
cd /opt/aegis && sudo git fetch origin && sudo git checkout feat/gmail-ops-team && sudo git pull --ff-only

sudo mkdir -p /etc/aegis
sudo cp /opt/aegis/examples/http-tools.gmail.json /etc/aegis/http-tools.json

# API keys for the tools, built from the MS .env (never paste them anywhere)
sudo bash -c '
  grep -E "^ADMIN_API_KEY=" /opt/cbt/GMAIL_MS/.env | sed "s/^ADMIN_API_KEY=/GMAIL_MS_ADMIN_KEY=/"  >  /etc/aegis/mcp.env
  grep -E "^AGENT_MS_KEY="  /opt/cbt/GMAIL_MS/.env | sed "s/^AGENT_MS_KEY=/GMAIL_MS_AGENT_KEY=/"   >> /etc/aegis/mcp.env'
sudo chown ubuntu /etc/aegis/mcp.env && sudo chmod 600 /etc/aegis/mcp.env

sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-gmail-mcp /usr/local/bin/
```

### 4.2 Journal feeds

```bash
S=/opt/aegis/examples/gmail-ops/server
sudo install -m 755 $S/aegis-journal-feed          /usr/local/bin/
sudo install -m 644 $S/aegis-journal-feed@.service /etc/systemd/system/
sudo install -m 644 $S/logrotate-aegis-feeds       /etc/logrotate.d/aegis-feeds
sudo systemctl daemon-reload
sudo systemctl enable --now aegis-journal-feed@cbt-gmail aegis-journal-feed@cbt-gmail-agent
```

**Check:**
```bash
systemctl is-active aegis-journal-feed@cbt-gmail aegis-journal-feed@cbt-gmail-agent   # active, active
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | /usr/local/bin/aegis-gmail-mcp | head -c 200; echo
```

### 4.3 The workspace

```bash
mkdir -p ~/gmail-ops && rsync -a --delete /opt/aegis/examples/gmail-ops/ ~/gmail-ops/
cd ~/gmail-ops && ./bin/code deployed agent && ./bin/code deployed ms
```
**Check:** each repo shows a commit, its branch, and `clean`.

### 4.4 Claude Code

```bash
curl -fsSL https://claude.ai/install.sh | bash          # installs to ~/.local/bin, no Node needed
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc && source ~/.bashrc
which tmux || sudo apt-get install -y tmux
env | grep -E 'ANTHROPIC_(API_KEY|AUTH_TOKEN)' || echo "clean"   # must be clean: a key blocks Remote Control
```

Sign in once:
```bash
cd ~/gmail-ops && claude
```
1. Choose **Claude account with subscription**. Open the link on any device,
   sign in with the Max account, and paste the code back.
2. **Trust the folder.** Use the Down arrow to select "Yes", then press Enter.
3. **Approve the MCP servers** `aegis` and `playwright`.
4. **Check:** ask *"Which subagents and which aegis tools do you have?"* You
   should get the 4 specialists and 16 aegis tools. (`/agents` no longer
   exists in recent versions.)
5. Type `/exit`.

### 4.5 The browser for the UI app

```bash
bash /opt/aegis/examples/gmail-ops/server/install-ui-browser
sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-ui-browser /usr/local/bin/
sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-ui-login   /usr/local/bin/

sudo install -m 600 -o ubuntu /dev/null /etc/aegis/ui.env
nano /etc/aegis/ui.env
```
`/etc/aegis/ui.env` holds three lines. **Type the password only here, never in a chat:**
```
UI_URL=https://cbt-destiin-new-fe.vercel.app/
UI_EMAIL=<login email>
UI_PASSWORD=<password>
```
Then sign in:
```bash
aegis-ui-login     # → ui-login: signed in, landed on /; session saved to …/ui-state.json
```
If Chromium reports missing libraries, run
`sudo ~/.aegis-browser/node_modules/.bin/playwright install-deps chromium`.

### 4.6 Start Remote Control (in the background)

```bash
tmux kill-session -t gmail-ops 2>/dev/null
tmux new-session -d -s gmail-ops -c ~/gmail-ops "$HOME/.local/bin/claude remote-control --name gmail-ops"
sleep 5; tmux ls; tmux capture-pane -p -t gmail-ops | grep -E "Connected|rror"
```
**Check:** `gmail-ops: 1 windows` and `✔ Connected · gmail-ops`. You can
close SSH now.

Use this one-line form. Typing `tmux new -s …` and then the commands
separately leaves Claude running **outside** tmux (see
[Troubleshooting](#7-troubleshooting)).

### 4.7 Microsoft Teams (optional)

In the **Aegis** team, `@Aegis <question>` runs the same agent team. You see
which agents work, live, in the question's thread. The answer lands in the
same thread, and an `@Aegis` reply in that thread continues the conversation.

```
You:  @Aegis why didn't TBR-2026-00523 get a reply?
  └ 🔎 Looking into it - I'll post what each agent is doing here.     (bridge, < 5 s)
  └ ▶ 📜 logs-investigator: tracing the email   ▶ 📊 system-state: thread + queues
  └ ✅ 📊 system-state completed in 12s · used ms_thread_conversation, agent_action_queue
  └ ✅ 📜 logs-investigator completed in 15s · used get_run
  └ ⚠️ Handed to a human: the CRM returned 500.  **Next step:** …     (answer card)
     Agents: 📜 logs-investigator · 📊 system-state · 💻 code-reader · 52s   [Show details]
You:  @Aegis what does the code do after a 500?           (reply in the same thread)
  └ 🔁 Continuing this conversation …   → answers with the earlier context
```

How it works:

```
@Aegis ─► outgoing webhook ─► https://olahive.com/aegis-teams/ ─► nginx ─► teams-bridge.py (127.0.0.1:3030)
  1. checks Teams' HMAC signature + TEAMS_ALLOWED_USERS, replies within 5 s
  2. claude -p "<question>" --output-format stream-json --append-system-prompt <Teams style>
     (--resume <session> when the thread already has one: ~/.aegis-teams/sessions.json, 7 days)
  3. reads the stream: task_started / task_notification = an agent started / finished,
     tool calls inside an agent = what it used; posts them every 8 s
  4. the last result event = the answer → card: summary + next step, agents used, [Show details]
  posting: Workflow webhook, body {thread_id, card, …} → "Reply with an adaptive card in a channel"
```

**Teams side, one time:**
1. Create a team with only you in it, named **Aegis**.
2. **Outgoing webhook:** open **⋯ → Manage team → Apps → Create an outgoing
   webhook**.
   - Name: **Aegis**
   - Callback URL: `https://olahive.com/aegis-teams/`
   - Copy the **security token**. It is shown once.
3. **Workflow:** in the channel, open **⋯ → Workflows**, choose **Send webhook
   alerts to a channel**, and copy its link.
4. **Make the workflow reply in threads** (needed for the live progress):
   1. Open **⋯ → Workflows → Send webhook alerts to Aegis → Edit**.
   2. Under the trigger, add **Microsoft Teams → Reply with an adaptive card
      in a channel**, and fill it in:

      | Field | Value |
      |---|---|
      | Post as | Flow bot |
      | Post in | Channel |
      | Team / Channel | Aegis / Aegis |
      | Message ID | expression `triggerBody()?['thread_id']` |
      | Adaptive Card | expression `triggerBody()?['card']` |

      If the card field refuses an object, use `triggerBody()?['card_json']`.
   3. **Delete** the old "Send each adaptive card" / "Post card in a chat or
      channel" step, so answers aren't posted twice.
   4. **Save.** The webhook link stays the same.

**Server side:**
1. **Secrets:**
   ```bash
   sudo install -m 600 -o ubuntu /dev/null /etc/aegis/teams.env
   nano /etc/aegis/teams.env
   #   TEAMS_HMAC_SECRET=<security token>
   #   TEAMS_POST_URL=<workflow link>
   #   TEAMS_ALLOWED_USERS=<your Teams id: send "@Aegis hi" and it tells you>
   #   TEAMS_THREAD_REPLIES=1            (only after step 4 above)
   ```
2. **The bridge:**
   `sudo install -m 644 /opt/aegis/examples/gmail-ops/server/aegis-teams-bridge.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now aegis-teams-bridge`
3. **nginx:** add this to the olahive.com `server { }` block, then run
   `sudo nginx -t && sudo systemctl reload nginx`:
   ```nginx
   location /aegis-teams/ {
       proxy_pass http://127.0.0.1:3030/;
       client_max_body_size 256k;
       proxy_read_timeout 10s;
   }
   ```
4. **After any change to `teams.env`:** `sudo systemctl restart aegis-teams-bridge`.
   The bridge reads the file only at start.

Watch it: `journalctl -u aegis-teams-bridge -f`. You'll see
`running (new|follow-up)` → `posted` (progress) → `finished in Ns (agents=…)`.

Notes:
- **Who can ask:** senders who aren't allowed are refused and their question
  never runs, which keeps the Max subscription single-user.
- **Who can read:** answers are visible to everyone in the Aegis team.
- **Follow-ups** must start with `@Aegis` (the grey-icon one). Teams only
  forwards mentions.
- **Queue:** one question runs at a time, and up to 5 wait.
- **Style:** the Teams answer style is in `TEAMS_STYLE` in `teams-bridge.py`.
  The browser keeps the full format from `CLAUDE.md`.

### 4.8 Code fixes approved by your senior (optional)

When an answer finds a code bug and knows the exact fix, it ends with a
`---FIX---` block. The bridge then:

1. **Drafts the change.** It makes a throwaway copy of the repo at the
   deployed commit. A separate Claude run that may only Read/Edit/Grep/Glob
   (no shell, no MCP, no web, no project settings) edits it. The result is
   a diff. Nothing is committed.
2. **Asks the senior.** A card goes to their **1:1 Teams chat**. It shows why,
   the files, the diff, and **Approve / Reject** links. Your thread shows
   "📨 Sent to your senior".
3. **Waits for a decision.** A link opens a confirm page with the full diff.
   Only the button on that page acts. Each link works once and only for its
   own decision.
4. **On approve only:** it pushes the exact approved diff as a new branch
   `aegis/fix-<title>-<id>` to GMAIL_AGENT or GMAIL_MS. It **never** merges,
   never opens a PR, never force-pushes and never touches `main` or the
   deployed checkout. A `pre-push` hook in Aegis's clone refuses any other
   branch. The result is posted to your thread and the senior's chat.

Setup:

1. **GitHub token:** create a fine-grained token on an account that can
   write to both repos. Resource owner: Destiin-AwsInfrastructure.
   Repositories: GMAIL_AGENT and GMAIL_MS only. Permission: Contents
   read and write. Nothing else. The org may need to approve it. Recommended:
   protect `main` in both repos so only reviewed PRs can merge.
2. **Senior's Workflow:** in Teams, Workflows, create a new flow from the
   *"Send webhook alerts to a chat"* template (if it isn't there, use
   *"When a Teams webhook request is received"* plus *"Post card in a chat
   or channel"*). Set it as follows:
   - Post as **Flow bot**, Post in **Chat with Flow bot**.
   - Recipient: **your senior's email**. It stays in the Workflow, not on
     the server.
   - Adaptive Card: the expression `triggerBody()?['card']`.

   Save it and copy its webhook link.
3. **Settings:** add to `/etc/aegis/teams.env`:
   ```
   TEAMS_APPROVAL_URL=<the senior Workflow's link>
   APPROVAL_SECRET=<output of: openssl rand -hex 32>
   PUBLIC_BASE_URL=https://olahive.com/aegis-teams
   GITHUB_TOKEN=<the fine-grained token>
   ```
   Then run `sudo systemctl restart aegis-teams-bridge`. No nginx change is
   needed, because `/aegis-teams/approval` already reaches the bridge.

Where things live: proposals in `~/.aegis-teams/proposals/` (600), and
Aegis's own clones in `~/aegis-fixes/`. Without these settings, a suggested
fix is only mentioned in your thread.

Limits:
- The approve link is not tied to a Teams login. It is safe because only the
  senior's chat has it, the token is random, and it works once.
- If the deployed commit isn't on GitHub, no fix is drafted.

---

## 5. Daily use

1. Open **claude.ai/code** (or the Code tab in the Claude app).
2. Pick the **gmail-ops** environment.
3. Start a **new session** and ask.

Good questions:

| Ask | Who answers |
|---|---|
| Is the system healthy right now? | system-state + logs-investigator |
| Why didn't thread `<gmail_thread_id>` get a reply? | logs + state, then code-reader |
| Did we receive an email from `<sender/domain>` this morning? | system-state (quarantine, pending) + logs |
| Why was `<thread or TBR>` handed to a human? | logs + state + code-reader |
| Is `TBR-2026-00529` showing in the UI, and is there a draft on it? | email-inspector + system-state |
| The reply on thread X looks broken. What's wrong with it? | email-inspector |
| What changed in the agent since yesterday? Did anything get worse? | code-reader + logs |
| What are all the mailbox addresses, and which one is failing? | system-state |

Tips:
- Give ids where you have them: `gmail_thread_id`, `gmail_message_id`, TBR
  number, mailbox address.
- Stay on **Opus**. Fable uses up the Max allowance faster.
- Each answer ends with **Evidence**. If something says "unknown", it means
  nothing proved it. Ask for the follow-up it suggests.

---

## 6. Operations

| Task | Command (on the server) |
|---|---|
| Is it running? | `tmux ls` and `tmux capture-pane -p -t gmail-ops \| tail -5` |
| Restart it (also after a server reboot) | `tmux kill-session -t gmail-ops; tmux new-session -d -s gmail-ops -c ~/gmail-ops "$HOME/.local/bin/claude remote-control --name gmail-ops"` |
| Look at it live | `tmux attach -t gmail-ops`. To leave: press **Ctrl+b**, release, then press **d** |
| Update to new code | `cd /opt/aegis && sudo git pull --ff-only && sudo cp examples/http-tools.gmail.json /etc/aegis/http-tools.json && rsync -a --delete examples/gmail-ops/ ~/gmail-ops/`, then restart. If a launcher in `server/` changed, also re-run its `sudo install` line |
| Renew the UI sign-in (inspector says "session expired") | `aegis-ui-login` |
| Renew it automatically (every 6 h; the UI session lasts about a day) | `(crontab -l 2>/dev/null; echo "0 */6 * * * /usr/local/bin/aegis-ui-login >/dev/null 2>&1") | crontab -` |
| Change the UI password | `nano /etc/aegis/ui.env`, then `aegis-ui-login` |
| Rotate the MS keys | re-run the `mcp.env` block from 4.1 |
| Feed health | `systemctl is-active aegis-journal-feed@cbt-gmail aegis-journal-feed@cbt-gmail-agent` and `wc -l /var/log/aegis-feeds/*.log` |
| Check the tools directly | `echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \| aegis-gmail-mcp \| head -c 300` |
| Disk used | `du -sh ~/.local/share/claude ~/.claude ~/.aegis-browser ~/.cache/ms-playwright` |
| Teams bridge | `systemctl status aegis-teams-bridge`, `journalctl -u aegis-teams-bridge -n 50` |
| Re-login to Claude | `cd ~/gmail-ops && claude`, then `/login` |

Remote Control stops by itself after about 10 minutes without a network
connection. Restart it as above. Claude Code updates itself; restart after an
update so the new version is used.

---

## 7. Troubleshooting

These are the problems hit during setup, and their fixes.

| Symptom | Cause → fix |
|---|---|
| `fatal: detected dubious ownership` from `git -C /opt/aegis …` | `/opt/aegis` is root's. Use `sudo git …`. (`bin/code` passes `safe.directory` itself.) |
| Agent tools return `000` or connection refused | The agent listens on **8087**, not the `PORT` in its `.env`. Check `base_url` in `/etc/aegis/http-tools.json` |
| `mcp.env: syntax error` | Rebuild it with the block in 4.1. Never hand-edit placeholders into it |
| Login screen shows "No, exit" selected | Press Down to select "Yes, I trust this folder", then Enter |
| `/agents` says "wizard has been removed" | Normal in recent versions. Ask Claude to list its subagents instead |
| `aegis` shows failed in `/mcp` | You ran `claude` as root, or `/etc/aegis/mcp.env` isn't readable by ubuntu |
| Mailbox addresses show as `<EMAIL>`, and `ms_mailbox` gives 404 | Old `/etc/aegis/http-tools.json`. Copy it again from the repo (the two mailbox tools have `"redact": false`) |
| `tmux attach` says `no sessions`, or `duplicate session`, or `[exited]` | Claude ended up outside tmux. Use the one-line start in 4.6 |
| Ctrl+b d does nothing | Press Ctrl+b, **release**, then d. Or use the one-line start, which needs no keys |
| The browser shows no gmail-ops session | The tmux session ended. Run `tmux ls`, then restart |
| Inspector reports "UI session expired" | `aegis-ui-login` |
| `aegis-ui-login`: still on the sign-in page | Wrong credentials, or the login form changed. See `~/.aegis-browser/out/login-failed.png` |
| Browser call "Blocked: the browser may only open…" | Working as designed: the URL is outside `UI_URL`'s origin |
| Remote Control refuses to start, mentioning an API key | Unset `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN`. Remote Control needs the subscription login |

---

## 8. Known gaps and next steps

| # | Gap | Effect | Plan |
|---|---|---|---|
| 1 | This server is **stage** (logs tagged `environment=stage`; the UI app uses `destiin-crm-dev`) | Answers describe stage, not live mail | `ip-172-31-3-139` also has `/opt/cbt/GMAIL_AGENT` and is probably production. Repeat this setup there with a second session (`gmail-ops-prod`) |
| 2 | The feed uses `journalctl -o cat`, so lines have **no timestamps**, and Aegis held only ~29 lines (none from the agent or the watch-renewal worker) | Timelines are thin, and nothing can be matched by time | Needs a sample of real lines (`tail /var/log/aegis-feeds/*.log`) before changing the format. Prefixing the journal timestamp naively breaks JSON parsing (tested) |
| 3 | The flow spec has no **critical steps** marked | Every run's verdict is "unknown", so hollow runs aren't detected | Mark `inbound_processed`, `ignored_*`, `manual_handover` as critical in the Aegis UI |
| 4 | Mailbox A (company `314d0bd0…`) on stage: watch **FAILED**, 2 auth failures, history stuck at 5616 | Mail to it is not picked up | MS owner: reconnect its OAuth and start the watch again, then backfill from history 5616 |
| 5 | The MS `watch_renewal` worker here is a *follower*; another MS instance holds the leader lock | Renewal may be done elsewhere | Find which instance is the leader (probably item 1) |
| 6 | Teams answers are a single card with limited markdown (no tables) | Tables from the lead show as plain text | Adjust the answer format for Teams, or build richer cards |
| 7 | The UI's first load logs a console error, and `/help` redirects to `/help?__recovered=1` | Possibly a UI bug | Ask the inspector to read the console error and report it to the UI owner |
| 8 | UI account is a full user | A wrong click could act | Switch `/etc/aegis/ui.env` to a view-only account if the app supports one. **Change the current password**: it was shared in a chat during setup |
