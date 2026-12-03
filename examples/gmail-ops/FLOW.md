# Gmail Ops: how it is built

Gmail Ops is an investigation layer beside the Gmail MS and Gmail agent. It
does not sit in their request path. The services continue processing email
whether Aegis is running or not.

## System map

```text
Gmail push / Pub/Sub
        │
        ▼
  Gmail MS intake ──────────────┐
        │ delivery              │ logs
        ▼                       │
  Gmail agent ─► CRM / CBT      │
        │ reply or handover     │
        └───────────────────────┘
                    │ journald
                    ▼
          read-only journal feeds
                    │ files
                    ▼
        Aegis combined pipeline
                    │
                    ▼
              Aegis MCP ─────────┐
                                  │
  Claude Code lead ──────────────┤
        ├─ logs investigator      │
        ├─ system-state ──────────┴── read-only GET APIs
        ├─ code reader ────────────── deployed Git snapshots
        └─ email inspector ────────── signed-in Destiin UI
                    │
                    ▼
          evidence-backed response
```

## Ingestion and correlation

The `aegis-journal-feed@` systemd units read each service's journal and append
to separate feed files. They also persist cursors so a restart can continue
reading. Aegis tails both files as sources in one project pipeline.

At a high level, Aegis processes each record as follows:

1. **Ingest:** read new records from the configured files.
2. **Normalize:** parse timestamps, levels, and messages; fold continuation
   lines; redact sensitive values; fingerprint recurring message templates.
3. **Correlate:** extract a configured run key from event text and associate
   events with a trace/run.
4. **Store and understand:** persist normalized data per Aegis project, learn
   templates and event patterns, and compare runs with the configured flow
   specification.
5. **Detect and group:** apply deterministic detectors to the observed events
   and group related signals into incidents.
6. **Expose evidence:** MCP read tools return runs, incidents, verdicts, the
   flow specification, and overview counts to the agent team.

For this integration, the launcher sets:

```text
AEGIS_RUN_KEYS=gmail_message_id,gmail_thread_id
```

The message ID is the primary way to follow one email across both services;
the thread ID helps relate messages in a conversation. Correlation is only as
good as the identifiers present in the logs. If a run cannot be found, the
investigator must report that rather than invent a timeline.

Normalized/redacted events are stored by Aegis. The source logs remain owned
by the service and are read, not rewritten. Check the current Aegis storage
and retention behavior before setting production retention expectations.

## Investigation flow

The lead instructions live in `CLAUDE.md`; specialist prompts live in
`.claude/agents/`. The lead divides a question by evidence type:

| Specialist | Evidence source | Use it for |
|---|---|---|
| `logs-investigator` | Aegis MCP | What happened, in what order, with what logged outcome or error. |
| `system-state` | Gmail MS and agent HTTP GET tools | Where the email/thread is now: queued, failed, quarantined, replied, or handed over. |
| `code-reader` | Deployed repository via `bin/code` | Which code rule produced an observed behavior at the deployed commit. |
| `email-inspector` | Restricted Playwright browser and thread GET tool | What the UI displays and what a stored draft/reply looks like. |

Typical question flow:

1. Identify available IDs: message ID, thread ID, mailbox, TBR/request number,
   or action-queue item.
2. Query Aegis for the run and query live system state independently.
3. Compare the log's claimed outcome with the stored thread/queue state. A
   `reply sent` log without an outbound message in stored state is a mismatch
   to investigate, not proof of customer receipt.
4. Once the failed or surprising step is concrete, ask the code reader to
   inspect the deployed commit and report `repo:path:line` evidence.
5. Use the UI inspector only when the question is about what a user sees.
6. Return a concise result, timeline, reason, next step/owner, and evidence.
   Mark unresolved claims as unknown.

## Email lifecycle the logs should describe

```text
Gmail push
  → MS Pub/Sub intake and mailbox/company routing
  → quarantine if no company can be matched
  → delivery to agent (success, retry, or permanent failure)
  → agent webhook and gating
      ├─ ignored_* (duplicate, self, auto-reply, unsupported, etc.)
      ├─ manual_handover
      └─ inbound_processed (replied / handover / advanced / listening / awaiting_human)
  → reply sent, reply-send failure, or mailer-disabled-not-sent
```

Exact event names vary with the deployed service version. The investigators'
prompts list the current event patterns they expect; always quote the actual
tool output as evidence.

## Aegis integration boundary

The MCP process is launched for the Claude Code workspace and communicates
over standard input/output using JSON-RPC. It does not need an inbound port.
Its tools combine:

- **Aegis-derived evidence:** recent runs, verdicts, incidents, flow spec,
  incident history, and overview.
- **Declared system-state tools:** `examples/http-tools.gmail.json` describes
  bounded GET endpoints on the local Gmail MS and agent APIs.

The HTTP toolbox accepts only GET, sends only declared path/query parameters,
loads secrets from environment variables, bounds response sizes, and redacts
responses by default. Do not add a mutating endpoint to this toolbox.

The optional browser MCP has its own URL guard and restricted tool allowlist.
It should be limited to the UI app's origin and a view-only account when
available. It is evidence collection, not browser automation for business
actions.

## Safety boundaries

- Gmail services are not modified, restarted, or reconfigured by investigations.
- Journal feeds are read-only with respect to the source journal.
- Live API tools are GET-only and credentials are not exposed to the model.
- `bin/code` reads Git objects and deployed checkout status; it does not fetch,
  checkout, or write source code.
- Claude permissions deny file edits and Git writes for normal investigations.
- Browser actions that submit, save, approve, delete, upload, run arbitrary
  JavaScript, inspect storage/cookies, or read network traffic are denied.
- The optional senior-approved fix flow is separate and is the only documented
  write path: it drafts from a deployed commit and can push an approved change
  only to a new `aegis/fix-*` branch. It does not merge or deploy that change.

## Runtime files (keep these in the workspace)

These are not extra human documentation; they are loaded or executed by the
system:

| Path | Runtime role |
|---|---|
| `CLAUDE.md` | Lead agent role, investigation policy, and answer format. |
| `.claude/agents/*.md` | Specialist roles, tool access, and evidence rules. |
| `.claude/settings.json` | Tool allow/deny policy and browser-guard hook registration. |
| `.claude/hooks/browser-guard` | Restricts browser navigation to the allowed UI origin. |
| `.mcp.json` | Declares Aegis and optional browser MCP launchers. |
| `bin/code` | Read-only deployed-code inspection helper. |
| `server/*` | MCP/feed/browser/Teams launchers, units, and optional fix workflow. |

The three human-facing docs are `README.md`, `DEPLOY.md`, and `FLOW.md`.
