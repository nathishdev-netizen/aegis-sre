# Gmail Ops: setup and daily use

Gmail Ops is a read-oriented investigation team for the Gmail MS and Gmail
agent. Ask a question about an email or thread; the lead agent gathers log,
live-state, deployed-code, and (when needed) UI evidence, then returns a
grounded answer. It is an investigation tool, not part of the email delivery
path.

## Documentation

- [Setup and run](README.md) — prerequisites, local configuration, and daily use.
- [Deploy and operate](DEPLOY.md) — server installation, optional integrations,
  upgrades, and operational checks.
- [How it is built](FLOW.md) — architecture, data flow, agents, and safety model.

## Requirements

- Python 3.10+ for Aegis; no Python third-party packages are required by Aegis.
- A Linux server for the documented journal-feed deployment.
- Claude Code with a signed-in subscription session for Remote Control. Keep
  `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` unset in that session.
- Read access to the Gmail MS and Gmail agent logs and their deployed Git repos.
- Optional: a signed-in, view-only Destiin UI account and browser setup if UI
  checks are needed.

For hosted setup, follow [DEPLOY.md](DEPLOY.md). For a local developer setup,
clone the Aegis repository, set up the Gmail Ops workspace, and configure the
MCP server with local paths and credentials:

```bash
git clone https://github.com/ORG/AEGIS.git aegis
cd aegis
export AEGIS_RUN_KEYS=gmail_message_id,gmail_thread_id
export AEGIS_HTTP_TOOLS="$PWD/examples/http-tools.gmail.json"
export GMAIL_MS_ADMIN_KEY='replace-with-admin-key'
export GMAIL_MS_AGENT_KEY='replace-with-agent-key'
```

Keep keys in a local, untracked environment file rather than shell history.
For a quick Aegis-only log inspection without the Gmail APIs, run
`python3 -m aegis.mcp_server /path/to/ms.log gmail --combine=/path/to/agent.log:gmail-agent`.
For the full agent workflow, point the MCP commands in `.mcp.json` at a launcher
that supplies those environment variables and log paths, then start Claude
Code from `examples/gmail-ops/` so it loads the `CLAUDE.md` and `.claude/`
instructions.

## Start a session

From the configured `examples/gmail-ops/` workspace:

```bash
claude
```

Approve the configured `aegis` and, if installed, `playwright` MCP servers.
For a persistent server session, use the Remote Control command in
[DEPLOY.md](DEPLOY.md).

Ask with an identifier whenever possible:

- `Why did message <gmail_message_id> not get a reply?`
- `Where is thread <gmail_thread_id> now?`
- `Why was action-queue item <id> handed to a human?`
- `Is request <TBR number> visible in the UI, and is there a draft?`

The lead normally checks logs and live state first, then asks the code reader
to inspect the relevant deployed code. The UI specialist is used for questions
about what a person sees. Answers should include a short result, timeline,
cause, next step, and evidence. If the available evidence does not settle a
claim, the answer should say `unknown` and explain what would resolve it.

## Safety and data handling

- The Gmail MS and agent are observed, not called to perform mailbox actions.
- The configured HTTP tools use `GET` only. They do not send or approve email,
  change a queue item, or alter mailbox configuration.
- The deployed-code reader uses read-only Git inspection commands.
- The browser is restricted to the configured UI origin. It may search and
  inspect; it must not send, approve, save, assign, or delete.
- Credentials belong in protected server environment files, never in prompts,
  source files, or chat. Log and API results should be treated as sensitive;
  personal data should be masked in investigation summaries.
- The optional senior-approved code-fix workflow is separate from normal
  investigations. See [DEPLOY.md](DEPLOY.md#optional-senior-approved-fix-proposals).

Conversation transcripts are handled by the Claude service used for the
session. Apply the organization's data-retention and access policies before
using real customer information.

## Troubleshooting

| Symptom | First check |
|---|---|
| Aegis tools are missing | Check the MCP launch command, its environment, and `/mcp` in Claude Code. |
| A run is missing | Confirm the journal feeds are active, logs contain the message/thread ID, and the run is still in Aegis's recent in-memory index. |
| Live API tool returns 401 or cannot connect | Check the corresponding key, local service bind address, and configured base URL. |
| UI inspector says the session expired | Run `aegis-ui-login` on the server; do not give the password to the agent. |
| Remote Control does not connect | Check the Claude subscription login and ensure API-key environment variables are unset. |
| A run verdict is `unknown` | Review the flow spec and mark required/critical steps only after confirming expected business behavior. |

For service installation, restart, log, and upgrade commands, see
[DEPLOY.md](DEPLOY.md#operations).
