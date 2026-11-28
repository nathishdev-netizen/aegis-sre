# gmail-ops: a read-only agent team for the Gmail MS and agent

Claude Code, the agent team and every tool run **on the server**, next to the
services they watch. Reach it from any machine with a terminal on the server
now, and from Teams later. Nothing runs on, or depends on, a laptop.

Ask about any email. A lead agent splits the question across four
specialists, runs them in parallel where it can, cross-checks what they find
and answers with evidence.

```
you ──► lead (CLAUDE.md)
          ├─ logs-investigator  ─► Aegis: one email's lines across both services, verdicts, incidents
          ├─ system-state       ─► Aegis HTTP tools: MS queues, mailboxes, workers, thread; agent handovers
          ├─ code-reader        ─► ./bin/code: the deployed checkouts, read through git only
          └─ email-inspector    ─► the reply's content (browser screenshots once a browser is installed)
```

Nothing in the Gmail agent or Gmail MS is changed. Every tool reads:
GET-only HTTP calls enforced in code, and git reads that never check out,
fetch or write.

## One-time setup (on the server)

```bash
# 1. Aegis on this branch
cd /opt/aegis && sudo git fetch origin && sudo git checkout feat/gmail-ops-team

# 2. The tool list (check base_url: MS on 8090/gmail, agent on 8087/emailagent)
sudo mkdir -p /etc/aegis
sudo cp /opt/aegis/examples/http-tools.gmail.json /etc/aegis/http-tools.json

# 3. Secrets for those tools, built from the MS .env, readable only by ubuntu
sudo bash -c '
  grep -E "^ADMIN_API_KEY=" /opt/cbt/GMAIL_MS/.env | sed "s/^ADMIN_API_KEY=/GMAIL_MS_ADMIN_KEY=/"  >  /etc/aegis/mcp.env
  grep -E "^AGENT_MS_KEY="  /opt/cbt/GMAIL_MS/.env | sed "s/^AGENT_MS_KEY=/GMAIL_MS_AGENT_KEY=/"   >> /etc/aegis/mcp.env'
sudo chown ubuntu /etc/aegis/mcp.env && sudo chmod 600 /etc/aegis/mcp.env

# 4. The tool launcher
sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-gmail-mcp /usr/local/bin/aegis-gmail-mcp

# 5. Claude Code, logged in with your own Claude account
npm install -g @anthropic-ai/claude-code
claude          # first run prints a login link: open it on any device, paste the code back
```

Check the tools answer:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | /usr/local/bin/aegis-gmail-mcp | head -c 300
```

## Use it

```bash
cd /opt/aegis/examples/gmail-ops && claude
```

`/mcp` should show `aegis` connected; `/agents` lists the four specialists.

- Is the system healthy right now?
- Why didn't thread `1a1eab0503cb817b` get a reply?
- Did we receive an email from ravi@… this morning?
- Why was this handed to a human?
- The reply on thread X looks broken - what's wrong with it?
- What changed in the agent since yesterday, and did anything get worse?

Headless, for scripts and for the Teams bridge:

```bash
claude -p "Why didn't thread 1a1eab0503cb817b get a reply?" --output-format json
```

## Storage

Code is read straight from the deployed checkouts with `git show <sha>:<path>`.
Nothing is cloned or fetched.

## Browser (optional, later)

Screenshots of replies and CRM pages need a headless browser on the server.
Add the `playwright` entry back to `.mcp.json` and `enabledMcpjsonServers`
when you choose to install it.
