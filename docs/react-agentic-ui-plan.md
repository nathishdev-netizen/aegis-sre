# Aegis React workspace plan

Build one browser dashboard for the SRE workflow: **see what changed, investigate why, review an action, and verify the outcome**. The main screen should help an operator get from a signal to the evidence in a few clicks. The agent stays alongside that work and can bring a run, incident, or review into view.

The first release is for one local operator. Use the existing Python engine and self-hosted CopilotKit gateway. This is a frontend plan. Backend additions needed for richer agent behavior are called out separately.

## What it should feel like

```text
Aegis                                     Shipyard · Live     Reviews
────────────────────────────────────────────────────────────────────
Overview    Incidents / Missing stock reservation     Agent
Incidents   Severity · last observed · affected runs  Context: ORD-88409
Runs                                                  Explain this incident
Logs        Summary | Timeline | Evidence | Fix        Compare healthy run
Project                                               Draft a fix
Reviews     09:08:29  Order completed                  ──────────────────
Sources     Expected  Stock reserved · missing        Finding + evidence
Audit                                                 Review request
            [Open run] [Investigate]                  Ask about this incident…
```

- **Layout.** Use a narrow navigation rail, a central workspace, and a collapsible agent panel. Give timelines, diffs, and logs the full workspace width when expanded. At smaller widths, open the agent as a full-height drawer and keep the selected record in the workspace.
- **Visual language.** White panels on a cool off-white canvas, dark ink for long reading, subtle dividers, and a restrained violet accent. Use amber for a review or degraded state, red for failures or destructive actions, green for verified success, and a neutral treatment for unknown. Always include status text. Use a sans-serif such as Geist for the UI and monospace for timestamps, logs, patches, and IDs.
- **Density.** Prefer a compact incident table and a readable detail view. Use sparklines where timing or changes matter, with text values beside them. Keep one primary action per view. Avoid decorative charts, oversized cards, and animations that compete with incoming events.
- **Operator controls.** Keep keyboard focus visible. Support tab navigation, Esc to close the agent drawer, and a shortcut to search. Pause auto-scroll when someone inspects an older line. Announce important status changes without reading each new log line aloud.

## What ships in the dashboard

| Screen | What the operator can do | Backend coverage |
|---|---|---|
| **Overview** | See what is being watched, source health, active incidents, verdict counts, and the latest useful changes. Open a finding directly. | State, health, overview, live events, brief toggle. |
| **Incidents** | Filter recent incidents. Inspect ranked causes, timeline, evidence, precedents, impact where available, and outcomes. Explain, investigate, suppress a noisy template, or start a fix. | Incident list and detail, history, explanation, investigation, suppress and record outcome. |
| **Runs** | Filter achieved, degraded, failed, hollow, and unknown runs. Compare observed steps with the expected purpose. Drill into a recent run and open its evidence in the agent. | Verdicts and expected steps from state, recent run lookup. |
| **Logs** | Follow redacted recent events, filter by service and level, pause display, and copy a line or open its related run when an ID is available. | Live state and recent event windows. Local filters cover loaded data. |
| **Project** | Inspect flow, expected steps, dependencies, and code analysis. Analyze a configured repo, generate a brief, build a code graph, simulate a dependency failure, and review a purpose change. | State, analyze, understand, build code graph, simulate, draft and save purpose. |
| **Reviews** | See pending and recent actions. Review scope, approve or reject, track completion, and retrieve the result after a reload. | Approval list, detail, decision, and operation results. |
| **Sources** | Pick a configured file or a detected port, combine a second source, detach, select or check a connector, choose its service, and start or stop watching. Put demo, manual ingest, clear run, and project deletion under explicit controls. | Source IDs, port discovery, provider profiles and management actions, and runtime controls. |
| **Audit** | Review operation history and outcomes. Filter the report by time window and download it. | Approval ledger, audit query, HTML download, and available verification results. |

**Fixes belong inside the incident.** Show the proposal, diff, files, and available test evidence. Draft, apply, and revert each have their own action review. Retry a draft from its recorded result. After applying, offer outcome recording and verification. Show “too early” or “insufficient evidence” as returned by the backend.

## How the agent participates

1. **Give the agent a visible subject.** From an incident or run, “Ask about this” opens the panel with a context chip. Use explicit commands with the selected ID for supported actions, such as `investigate INC-1`. Ordinary questions currently use the recent-run chat path, so label that scope clearly. A selected incident chip alone does not change the backend scope of free text.
2. **Put useful results on screen.** Render typed investigation data as a finding with evidence, then offer “Open incident” or “View run” based on known IDs. Render generic replies as text. Let the operator keep reading logs while the agent is busy.
3. **Show real progress.** For the first release, show the AG-UI run starting, the completed answer or error, and a pending review if one was created. Show execution progress from the operation record. Intermediate investigation steps need new backend events. A spinner must not claim that a specific tool has run.
4. **Keep suggested actions close to the evidence.** On a hollow run, offer “Show expected steps” and “Compare a successful run.” In a fix discussion, offer “Review patch” only when the backend reports a proposal. A suggestion can open a view or prepare a review.

### Human approval

Use one review component for chat and dashboard actions. Chat's `pending_approval` is a pointer to the server record. Fetch that record before rendering buttons. An action initiated through a dashboard control uses the same record.

- Show the operation, project, exact target, and expected effect. For patches, include the diff and test scope. For purpose changes, show the before and after steps. For deletion, show the exact project name and deletion scope.
- Submit only the approval ID and decision to the dashboard API. Disable duplicate submissions while the request is pending, then use the returned state. Show pending, rejected, expired, stale, executing, succeeded, failed, or interrupted as applicable.
- Poll an executing record and refresh affected views only after the backend reports the result. A stale review offers a new preview. An interrupted write links to the operation record for inspection. Refreshing or closing chat leaves the review available under Reviews.
- Require the server's decision endpoint even when the review is displayed inside CopilotKit. A message, tool callback, or client state change grants no authority. [CopilotKit HITL guidance](https://docs.copilotkit.ai/human-in-the-loop)

## Frontend architecture

```mermaid
flowchart LR
    UI[React workspace] -->|Snapshot, queries, reviews and telemetry| GW[Local gateway]
    Chat[CopilotKit agent panel] -->|CopilotKit Runtime| GW
    GW -->|Dashboard API and AG-UI| Aegis[Python Aegis]
    Aegis --> Stores[Project stores and approval ledger]
```

| Choice | How it applies |
|---|---|
| **React, TypeScript, Vite** | Put the app under `frontend/`. Use Vite's development proxy for `/api` and serve the eventual static build under the same origin as the gateway. Keep the current backend processes. |
| **Routes for workspace views** | Use React Router. Keep selected incident or run IDs and filters in URLs where useful. Bind the selection to the active source and clear stale context when the source changes. Treat routes to older incidents or runs as best effort with the current retention. |
| **API and live state** | A small typed HTTP client and one authenticated stream at `/api/v1/events`. Use streaming `fetch` with the bearer header. Load `/api/v1/agent/state` on startup and after reconnect. Treat incoming events as full snapshots, cancel the stream on logout, and debounce rapid renders in the log view. |
| **CopilotKit** | Mount the v2 provider against `/api/copilotkit` with agent ID `aegis`. Start with `CopilotChat` slots for the composer and messages. Use `useAgent` for run and review state. Check and pin the React SDK against the installed Runtime before building custom components. [CopilotChat](https://docs.copilotkit.ai/reference/v2/components/CopilotChat), [useAgent](https://docs.copilotkit.ai/reference/v2/hooks/useAgent), [Runtime](https://docs.copilotkit.ai/backend/copilot-runtime) |
| **State ownership** | Keep backend snapshots and operation records in one query cache. Use route state for navigation, component state for drawers and inputs, and CopilotKit for chat. Keep the approval record authoritative in the backend. |
| **Credentials** | The local Vite proxy reads the operator token from `.env` and sends it to the gateway for same-origin API and Runtime requests. Hosted identity and tenancy are a separate rollout. |
| **Components** | Share a small set across screens: status, timeline, evidence, empty state, and review. Use named action labels and purpose-built forms for sensitive operations, informed by the backend schemas. Add table virtualization when volume warrants it. |

### Additional features worth building

| Feature | When to build it |
|---|---|
| **Run comparison** | First follow-up. Compare two retained runs side by side, highlighting missing steps, latency differences, and linked evidence. The first version can use the existing recent-run query. |
| **Investigation brief** | First follow-up. Copy or export a factual summary with incident ID, timeline, citations, approved actions, and verification status. Use the current evidence and ledger and label generated wording. |
| **Command palette and saved filters** | After the core views. Jump to a run, incident, or action. Keep saved filters scoped to a source. |
| **Context-aware follow-up questions** | Requires a backend addition. Carry validated source, incident, and run context into chat requests so “why did this happen?” works on the selected item and handles source changes correctly. |
| **Live investigation milestones and evidence links** | Requires structured backend updates and stable evidence IDs. Expose observed tool progress and open a specific line from a citation when the line is still retained. |
| **Team handoff and shared history** | Hosted phase. Add durable conversations, assignments, saved investigations, and scoped permissions once authentication and data isolation are in place. |

## Build sequence and release checks

1. **Connect one real workflow.** Build the shell, token entry, source picker, Incident and Runs routes, and the agent panel. Use Shipyard and check that the dashboard loads, chat runs, source review works, and telemetry reconnects.
2. **Finish incident work.** Add the incident timeline and evidence, run details, the review inbox, and patch preview. Verify that rejection leaves the target unchanged, duplicate approval executes once, expired or stale actions offer a fresh review, and an approved patch can be reverted from its recorded result.
3. **Complete dashboard coverage.** Add logs, project analysis, flow purpose review, connectors, audit, and administrative controls. Walk through the [backend parity checklist](backend-agent-integration-plan.md#feature-parity-checklist) with configured model and connector credentials before claiming those integrations are verified.
4. **Polish and verify.** Check keyboard and narrow-screen flows. Cover disconnected, no source, no model, unknown verdict, no retained evidence, expired action, and busy backend states. Verify that switching sources clears incompatible selection and chat context. Review the screens with live data and use fixtures for states that are hard to reproduce.

The first demo should tell one story: watch Shipyard, open a run where checkout returned success without reserving stock after the purpose is marked, compare the expected and observed steps, and review a source-change request from chat. Use a small, separate repository with a known proposal for the apply and revert walkthrough.
