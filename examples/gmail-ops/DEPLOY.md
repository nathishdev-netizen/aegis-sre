# Gmail Ops: deploy and operate

This guide deploys the Gmail Ops workspace on a Linux host that can read the
Gmail MS and Gmail agent journals and reach both services over loopback. Replace
example paths, service names, URLs, and account names with the values for your
environment. Do not copy credentials into this document.

## 1. Deploy Aegis and configure read-only tools

Check out the Aegis commit/branch you intend to deploy. Install Aegis using the
repository's deployment method, then set up the Gmail MCP launcher and tool
configuration:

```bash
sudo mkdir -p /etc/aegis
sudo cp /opt/aegis/examples/http-tools.gmail.json /etc/aegis/http-tools.json
sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-gmail-mcp /usr/local/bin/
```

Create `/etc/aegis/mcp.env`, readable only by the account that runs Claude Code
(shown here as `ubuntu`):

```bash
sudo install -m 600 -o ubuntu /dev/null /etc/aegis/mcp.env
sudoedit /etc/aegis/mcp.env
```

Set the variables referenced by `examples/http-tools.gmail.json`, for example
`GMAIL_MS_ADMIN_KEY` and `GMAIL_MS_AGENT_KEY`. Do not paste keys into shell
history, documentation, or chats. Confirm the service URLs in the JSON match
the actual bind addresses and ports.

The HTTP toolbox refuses methods other than `GET`; its path and query surface
is fixed by the checked-in JSON configuration. Keep it that way for the
read-only investigator.

## 2. Install journal feeds

The feed units copy the two services' journal output into files for Aegis to
tail. They do not change or restart the Gmail services.

```bash
S=/opt/aegis/examples/gmail-ops/server
GMAIL_MS_UNIT=your-gmail-ms-unit
AGENT_UNIT=your-gmail-agent-unit
sudo install -m 755 "$S/aegis-journal-feed" /usr/local/bin/
sudo install -m 644 "$S/aegis-journal-feed@.service" /etc/systemd/system/
sudo install -m 644 "$S/logrotate-aegis-feeds" /etc/logrotate.d/aegis-feeds
sudo systemctl daemon-reload
sudo systemctl enable --now "aegis-journal-feed@$GMAIL_MS_UNIT" "aegis-journal-feed@$AGENT_UNIT"
```

Replace the unit placeholders with the actual systemd unit names. Then check:

```bash
systemctl is-active "aegis-journal-feed@$GMAIL_MS_UNIT" "aegis-journal-feed@$AGENT_UNIT"
ls -l /var/log/aegis-feeds/
```

Make sure the Claude Code user can read the feed files and its cursor/state
directories. Do not loosen permissions on the original service logs to make
this work; grant access through an appropriate group or ACL.

## 3. Install the Gmail Ops workspace

The workspace contains the lead instructions, specialist definitions, MCP
configuration, browser guard, and code reader. Keep those files together:

```bash
mkdir -p ~/gmail-ops
rsync -a --delete /opt/aegis/examples/gmail-ops/ ~/gmail-ops/
```

Configure `bin/code`'s deployed repository paths to point to the actual Gmail
agent and Gmail MS checkouts. Verify both repositories report the deployed
commit and branch. The code reader should inspect deployed revisions, not a
developer's uncommitted working copy.

The tracked workspace files under `.claude/`, `.mcp.json`, `CLAUDE.md`,
`bin/`, and `server/` are runtime inputs or launchers. Do not remove them as
documentation cleanup.

## 4. Configure the optional UI inspector

Skip this section if UI inspection is not required. If it is, use a view-only
account where available.

Install the browser runtime and launchers:

```bash
bash /opt/aegis/examples/gmail-ops/server/install-ui-browser
sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-ui-browser /usr/local/bin/
sudo install -m 755 /opt/aegis/examples/gmail-ops/server/aegis-ui-login /usr/local/bin/
sudo install -m 600 -o ubuntu /dev/null /etc/aegis/ui.env
sudoedit /etc/aegis/ui.env
```

Set `UI_URL`, `UI_EMAIL`, and `UI_PASSWORD` in the protected environment file,
then run `aegis-ui-login` as the workspace user. The login helper stores a
browser session for the inspector; the model should not receive the password
or session token.

## 5. Configure and validate Claude Code

Install Claude Code and `tmux` as the workspace user. Sign in using the
subscription login, trust `~/gmail-ops`, and approve the configured MCP
servers. Do not run Remote Control with `ANTHROPIC_API_KEY` or
`ANTHROPIC_AUTH_TOKEN` set.

Validate the Aegis MCP process:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | /usr/local/bin/aegis-gmail-mcp
```

The response should list Aegis run/incident tools and the configured Gmail
read-only GET tools. Then start Remote Control in a persistent session:

```bash
tmux new-session -d -s gmail-ops -c ~/gmail-ops \
  "$HOME/.local/bin/claude remote-control --name gmail-ops"
tmux capture-pane -p -t gmail-ops | tail -20
```

Confirm that the session reports connected before closing the SSH session.
The feed units and Remote Control session are separate: systemd keeps the
feeds running; `tmux` keeps the Claude session alive.

## Optional: Microsoft Teams entry point

The Teams bridge accepts an outgoing webhook, authenticates it, runs the same
agent team headlessly, and posts progress and the answer to a thread. Configure
it only if Teams access is needed.

1. Set `TEAMS_HMAC_SECRET`, `TEAMS_POST_URL`, and `TEAMS_ALLOWED_USERS` in a
   protected `/etc/aegis/teams.env`. Configure thread replies if the Teams
   Workflow supports them.
2. Install `server/aegis-teams-bridge.service`, reload systemd, and enable the
   service.
3. Configure the public reverse proxy to forward the chosen callback path to
   the bridge's loopback bind address. Do not expose the bridge directly.
4. Test with an allowed user and confirm unauthorized senders are refused.

The bridge serializes work through a bounded queue. Limit access to the Teams
channel because answers may contain operational details.

## Optional: senior-approved fix proposals

`server/fixes.py` supports a separate, explicit approval flow. It drafts a
change in a clone at the deployed commit and can push only an approved diff to
a new `aegis/fix-*` branch. It does not merge, open a PR, or update a deployed
checkout. Normal Gmail Ops investigations do not need this feature.

Enable it only after reviewing the implementation and configuring the Teams
approval workflow, a scoped GitHub token with write access limited to the two
Gmail repositories, an approval secret, and the public callback URL. Protect
the target repositories' default branches and review the full diff before
approval. Without those settings, the agent may describe a fix but cannot push
one.

## Operations

```bash
# Agent session
tmux ls
tmux capture-pane -p -t gmail-ops | tail -30
tmux attach -t gmail-ops  # detach with Ctrl+b, then d

# Journal feeds
systemctl status "aegis-journal-feed@$GMAIL_MS_UNIT" "aegis-journal-feed@$AGENT_UNIT"
journalctl -u 'aegis-journal-feed@*' -f
ls -lh /var/log/aegis-feeds/

# Optional Teams bridge
systemctl status aegis-teams-bridge
journalctl -u aegis-teams-bridge -n 100
```

Restart the Remote Control session after a server reboot or Claude Code
upgrade. Restart `aegis-teams-bridge` after changing its environment file.
Renew the browser session with `aegis-ui-login` when it expires.

## Upgrade

1. Select and review the Aegis commit to deploy.
2. Update `/opt/aegis` to that commit.
3. Copy the updated `examples/http-tools.gmail.json` if its tool definitions
   changed.
4. Sync `examples/gmail-ops/` into `~/gmail-ops` and review local configuration
   before allowing `rsync --delete` to remove files.
5. Reinstall any changed launchers or systemd units, then reload systemd.
6. Restart the affected feed/bridge services and the Claude Remote Control
   session.
7. Check MCP tool listing, feed health, and a known recent test thread.

Do not blindly run `rsync --delete` over a workspace containing local
configuration; back up or externalize local-only files first.

## Common deployment issues

| Symptom | Likely cause / check |
|---|---|
| HTTP tools return 000/connection refused | Wrong loopback port or service base URL; check the unit's actual bind address. |
| HTTP tools return 401 | Wrong key or wrong header for that endpoint. |
| Aegis MCP fails to start | Check launcher permissions, Python environment, feed paths, and protected env-file readability. |
| Feed is active but no events arrive | Check journal unit names, journal permissions, cursor state, and whether the service is emitting logs. |
| UI is on its login page | Renew the saved session with `aegis-ui-login`; never enter credentials in chat. |
| Remote Control stops connecting | Check subscription login and unset API-key environment variables. |
| Verdicts remain `unknown` | Review the Aegis flow spec and explicitly mark confirmed critical steps. |

## Deployment limitations to account for

- Aegis can only diagnose evidence present in the feeds and APIs. Missing
  timestamps, request IDs, or outcome events weaken timelines and correlation.
- Aegis's recent-run lookup is in-memory; an old message may no longer be
  available through `get_run` even though the underlying feed file remains.
- Run verdict quality depends on a reviewed, purpose-marked flow specification.
- Validate every endpoint, service name, key, repo path, permission, and
  environment before using this setup against production mail.
