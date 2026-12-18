# Backend and Agent Integration Plan

**Scope:** backend and agent work needed to connect Aegis to a future React application using CopilotKit and AG-UI. This document does not plan the React screens or frontend architecture.

**Research checked:** 3 December 2026. CopilotKit and AG-UI APIs evolve; verify package versions and API signatures when implementation begins.

## Run the local backend

The [Python service](../aegis/agui.py) exposes Aegis through AG-UI and the dashboard API. [Local operations](../aegis/agent_actions.py) map requests to existing Aegis methods and enforce approvals. The [TypeScript gateway](../gateway/server.ts) serves both interfaces to React under one origin. CopilotKit Intelligence is optional and this setup works without it.

Start from the repo root on macOS or Linux with Python 3.10+ and Node 24+. Add two distinct, randomly generated values of at least 32 characters to your local `.env` for `AEGIS_OPERATOR_TOKEN` and `AEGIS_GATEWAY_TOKEN`. You can generate each value with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Add the source map below. Each source ID also names its Aegis project. Use a unique ID for each file and give the agent service sole ownership of those project stores while it runs.

```dotenv
AEGIS_AGENT_SOURCES='{"shipyard":"examples/shipyard.log"}'
# Optional. Configure trusted repository directories for project analysis and fixes.
AEGIS_AGENT_REPOS='{"my-project":"/absolute/path/to/repository"}'
# Optional. Maps profile IDs to existing Aegis provider entries. Keep secrets here.
AEGIS_AGENT_PROVIDER_PROFILES='{}'
```

Start Python from the repo root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[agent]'
python -m uvicorn aegis.agui:create_app --factory --host 127.0.0.1 --port 8601
```

Start the gateway in a second terminal from the repo root:

```bash
npm ci --prefix gateway
node --env-file=.env gateway/server.ts
```

### Backend contract

The local frontend server reads the operator token from `.env` and attaches it when proxying same-origin dashboard and CopilotKit requests. Keep the token out of frontend builds. The gateway token is for the Python AG-UI connection and cannot approve actions.

| Endpoint | Purpose |
|---|---|
| `/api/copilotkit` | CopilotKit Runtime URL with agent ID `aegis`. |
| `GET /api/v1/agent/state` | Aegis analysis, redacted live state, provider and source inventory, repository IDs and action parameter schemas. |
| `GET /api/v1/events` | Named `state` events. Use authenticated streaming fetch and reload the snapshot after reconnecting. |
| `POST /api/v1/queries/{name}` | Send a JSON object of query arguments. The state response lists supported queries. |
| `POST /api/v1/actions/{name}` | Prepare an action with its parameters. Render the returned review before collecting a decision. |
| `GET /api/v1/approvals` and `GET /api/v1/approvals/{id}` | Find recent reviews or poll an operation for its current status and result. |
| `POST /api/v1/approvals/{id}/decision` | Submit `{"decision":"approve"}` or `{"decision":"reject"}`. Poll while the status is `executing`. |
| `GET /api/v1/audit/download` | Download the audit report. Windows are `1`, `24h`, `week`, and `month`. |
| `GET /healthz` and `GET /api/v1/health` | Gateway liveness and user-authorized Python health. Internal startup checks use `/internal/healthz` with the gateway service token. |

Start with `watch shipyard`. Chat emits `pending_approval` as AG-UI state. The dashboard uses the same decision API for chat and button-driven operations. After approval, the [case-file planner](../aegis/canvas.py) answers questions about the current source. It covers overviews, failed and hollow runs, a single run or incident, reports, and fixes. Each answer is narration plus render-only `show_<kind>` tool calls; see [the case file architecture](case-file-architecture.md). `explain <incident-id>` and `investigate <incident-id>` use the model-backed incident tools, and other questions fall back to Aegis's recent-run chat. Use `action <name> <JSON arguments>` to request scoped operations through chat. Provider administration, wiping a project, manual log input and display controls live in the dashboard API.

Reviews expire after five minutes and are recorded in SQLite with the decision and result. Restarting marks pending reviews stale and running actions interrupted. An interrupted write needs operator review of the target before retrying. Successful applies record a backup under the same state directory, and revert uses that record and verifies the affected files. Purpose marking first prepares a draft, then `save_purpose` requires review of the spec change.

Use one Python worker and one local operator. Set `AEGIS_DATA_DIR` to use a separate Aegis data directory (default `~/.aegis`). The integration uses `<data-dir>/integration` unless `AEGIS_AGENT_STATE_DIR` is set. Use the separate data directory when running the legacy app alongside this gateway. Stop the local services with Ctrl-C. Hosted multi-user rollout still needs real user identity, workspace isolation and tenant-specific permissions.

## In plain language

Aegis already knows how to read logs, find unusual behavior, form incidents, investigate them, and prepare fixes. The Python backend can already answer ordinary requests from a web page.

The new adapter translates Aegis operations into AG-UI events for CopilotKit. The UI can send a question, receive the result, and display a review when the agent requests a change.

The proposed order is: first make the backend operations and their permissions clear; then add the AG-UI connection; start with read-only questions; and only after that add actions such as proposing or applying a fix, with explicit approval for changes.

### A few terms used below

- **AG-UI:** the event format CopilotKit uses to communicate with an agent while it is working. It carries messages, progress, tool activity, and results.
- **Adapter:** a small piece of backend code that translates between CopilotKit's AG-UI requests/events and Aegis's existing methods.
- **Tool:** a named operation the agent can call, such as looking up an incident or searching recent logs.
- **SSE:** a browser connection that lets the server send live updates. Aegis already uses SSE for dashboard state; AG-UI uses its own event format over a stream.
- **Runtime:** CopilotKit's server-side connection layer. It helps route agent requests and apply server-side integration features.

## Recommendation

Keep the existing Python Aegis engine as the source of analysis and operational behavior. Add a deliberate, versioned integration layer for the future frontend. That layer should:

1. Expose the existing read and action capabilities as stable application APIs using the parity checklist below.
2. Add an AG-UI-compatible agent endpoint for conversational, streaming agent runs.
3. Use the open-source TypeScript CopilotKit Runtime gateway to connect the frontend to that endpoint.
4. Keep authorization, model credentials, filesystem access, audit, and action approval on the server side.

The legacy HTTP interface serves the original dashboard. The integration adds a separate AG-UI endpoint. The existing `/events` endpoint streams dashboard snapshots; the AG-UI endpoint must accept a `RunAgentInput` and stream protocol events. AG-UI’s Python SDK provides typed events and an SSE encoder for this purpose. [AG-UI Python SDK](https://github.com/ag-ui-protocol/ag-ui/tree/main/sdks/python), [AG-UI server contract](https://github.com/ag-ui-protocol/ag-ui).

## Current situation

### Runtime layout

- `run.py` starts `app.server`, which serves the current HTML application and its API.
- `app.server._aegis()` lazily creates `aegis.server.AegisApp`; source attach routes notify both the original runtime and Aegis.
- `AegisApp` owns an ingest loop and a project `Pipeline` (`aegis/pipeline.py`). It follows a file or configured connector and returns analysis state from `AegisApp.state()`.
- `aegis/mcp_server.py` exposes a separate read-oriented MCP interface over newline-delimited JSON-RPC on stdio. MCP is useful to MCP clients but is not AG-UI and is not a browser HTTP API.
- A standalone `aegis.server` HTTP mode also exists, but currently exposes only a small set of GET/POST routes; it is not the complete API used by the main app.

### What the backend already does

The Aegis layers provide these usable backend capabilities:

| Capability | Current implementation |
|---|---|
| Read log files and connector data | L1 collectors and provider code; source discovery and attach logic in `AegisApp` |
| Parse, normalize, redact, template, and correlate events | L2 normalizer and trace linker |
| Store project analysis | Per-project SQLite `ProjectStore` under `~/.aegis/projects/` |
| Understand flows and repositories | L4 templates, flow specs, conformance, topology, project/code analysis |
| Detect anomalies and form incidents | L5 statistical detectors and L6 incident correlation/memory |
| Read current project state | `GET /api/aegis/state` via the main server |
| Explain and investigate incidents | `/api/aegis/explain`, `/api/aegis/investigate` |
| Analyze and understand a project | `/api/aegis/analyze`, `/api/aegis/understand`, `/api/aegis/build-code-graph` |
| Configure sources and providers | `/api/aegis/sources`, `/api/aegis/providers`, provider add/check/services/stream/remove routes |
| Propose and manage fixes | remediate, proposal, retry, apply, revert, verify, outcome routes |
| Stream current dashboard state | `GET /events` emits named SSE `state` and `ping` events |
| Query through an agent client | MCP tools for overview, incidents, run verdicts, flow spec, history, and run details |

The main route implementation is `app/server.py`; operations are implemented by `aegis/server.py`. The current `/api/ask` belongs to the original app runtime and answers about a limited recent run context. It should not be mistaken for a general Aegis investigation agent.

### Gaps in the legacy HTTP application

1. **No AG-UI run endpoint.** The legacy listener has no HTTP endpoint accepting AG-UI `RunAgentInput` and streaming `RUN_STARTED`, message, tool-call, state, and terminal events.
2. **Current SSE is a different contract.** `/events` broadcasts serialized dashboard state snapshots. It is useful for live cards but does not implement AG-UI.
3. **No unified conversational tool loop.** There are useful individual API operations and an Aegis investigator, but no frontend-facing agent adapter that selects tools, streams progress, handles cancellation, and maintains thread/run context under AG-UI.
4. **Current API contract is implicit.** The standard-library HTTP handler dispatches on path strings and returns ad hoc dictionaries. There is no OpenAPI schema or explicit API versioning.
5. **Local-only security assumptions.** Defaults bind to `127.0.0.1`, but the API has no application authentication or user/project authorization. Some actions can read repositories or modify files. It must not be exposed to a network as-is.
6. **Some routes have side effects and cost.** Applying/reverting a patch, wiping a project, streaming a provider, and model-backed investigations need explicit permissions and visible confirmation in the product contract.

## Target backend shape

In the diagram, the React application uses normal API requests for dashboard data, the existing live-state stream for updates, and AG-UI for conversations with the agent. The adapter connects AG-UI requests to Aegis's existing analysis methods.

```text
React + CopilotKit
       │
       ├── REST/JSON: dashboard queries and explicit operations
       ├── existing SSE: live log/analysis snapshots (or a documented replacement)
       └── AG-UI: agent runs, streamed messages/tool calls/state
                 │
        CopilotKit Runtime / authenticated gateway
                 │
        Aegis backend integration layer
          ├── API/service facade
          ├── AG-UI adapter and event encoder
          ├── tool registry with schemas and policy
          ├── thread/run context and cancellation
          └── auth, audit, budgets, confirmations
                 │
           Existing AegisApp / Pipeline / Store
```

CopilotKit's main repository is MIT-licensed, and its **TypeScript Runtime** can be self-hosted without CopilotKit Intelligence. CopilotKit's other language runtimes (including Python) currently require an Intelligence project and server-side key. Therefore, if the requirement is a free/open-source, self-hosted gateway, the clean fit is a TypeScript CopilotKit Runtime in front of an AG-UI endpoint provided by the Python Aegis backend. CopilotKit Intelligence is a separate optional service; do not assume its hosted features are part of the free self-hosted Runtime. [CopilotKit license](https://github.com/CopilotKit/CopilotKit/blob/main/LICENSE), [Runtime language/deployment matrix](https://docs.copilotkit.ai/backend/copilot-runtime).

For production, prefer the supported Runtime path over a direct browser-to-agent connection. CopilotKit documents the direct development connection as unsupported for production and notes that authentication and middleware become the application's responsibility. [runtime connection guidance](https://docs.copilotkit.ai/claude-sdk-typescript/backend/copilot-runtime).

The AG-UI Python SDK is a reasonable adapter foundation: it provides Pydantic event models and SSE encoding. The current Aegis server uses `http.server`; adding an ASGI endpoint (for example FastAPI + Uvicorn) in a dedicated adapter module/process is likely cleaner than hand-implementing protocol frames in the existing handler. The TypeScript Runtime would connect to this Python AG-UI endpoint as its agent. These are proposed implementation choices, not current repository dependencies. [AG-UI Python SDK](https://github.com/ag-ui-protocol/ag-ui/tree/main/sdks/python).

## Decisions for the first release

Run locally for one operator. Use the self-hosted TypeScript CopilotKit Runtime with the existing Python model routing and budgets. Each existing operation should remain available in the integrated product. The agent can perform bounded reads and request scoped operations. Dashboard controls handle configuration and administration, and share the same approval endpoints when an operation needs review.

For hosted use, carry verified actor and workspace identity from the gateway to Python and authorize every action and resource lookup. Introduce a dedicated pipeline and storage context per configured workspace or project. Hosted workers see logs through configured collectors or connectors, and cannot access files on the user's laptop merely because a browser is connected. Keep hosted access disabled until auth, resource isolation, retention, and concurrency checks pass.

## Feature parity checklist

Every row is a release check. The backend maps the items below to the new API. Checkboxes record end-to-end coverage, so an implemented route can still have an open box. The local check exercised Runtime discovery, AG-UI streaming, approval and rejection, service-token rejection, stale and repeated decisions, file attach, state and telemetry, and apply and revert in a throwaway Git repository. It did not exercise live providers or model-backed workflows. Route names under a shared prefix omit that prefix for readability. “Confirm” means server-enforced approval. A deliberate dashboard action can open the same review flow as an agent request.

| Done | Existing feature and entry point | How it stays available |
|---|---|---|
| [x] | Startup and health, `run.py` and `/healthz` | Keep the legacy startup. Add gateway liveness and Python readiness that distinguish an idle service from an unhealthy ingest loop. |
| [ ] | Live brief, raw runtime detail, timeline, recent lines, metrics, baselines, `/api/state` and `/events` | Dashboard reads and reconnectable telemetry. Use a redacted projection for the new API. Agent reads scoped summaries and evidence. |
| [ ] | Source discovery and refresh, `/api/ports`, `/api/ports/refresh`, `/api/aegis/sources?force=1` | Dashboard lists safe source descriptors. Keep full server paths private to the operator where possible. |
| [ ] | Attach or switch files and ports, combine logs, detach, `/api/attach`, `/api/trace-port`, `/api/aegis/combine`, `/api/detach` | Dashboard or agent requests a source change. Confirm the selected source. Resolve source IDs through server configuration and update both runtime views coherently. Check file and port attachments separately. |
| [ ] | Manual log input and demo, `/api/log`, `/api/demo/start` | Explicit dashboard controls. Keep demo data separate and confirm when switching an active source. Check which runtime receives manually entered lines. |
| [ ] | Clear run and brief toggle, `/api/reset`, `/api/dev-mode` | Explicit dashboard controls. Confirm clearing the current run. Preserve the distinction between resetting live state and deleting stored project data. |
| [ ] | Connector inventory, configuration, check, service discovery, start/stop and remove, `/api/aegis/providers` and `/api/aegis/provider/{add,check,services,stream,remove}` | Dashboard configuration. Confirm changes and start/stop. Check and discovery operate on registered providers only. Keep credentials out of agent context and API responses. |
| [ ] | Aegis state, templates, counts, signals, ranked incidents, redacted events, precedent patterns and accuracy, `/api/aegis/state` | Dashboard read API plus bounded agent tools. Preserve evidence and correlation provenance where available. |
| [ ] | Recent runs, verdicts, flow spec, expected steps and evidence, `/api/aegis/state` and MCP `get_run` / `get_run_verdicts` / `get_flow_spec` | Dashboard views and read tools. Distinguish unknown verdicts, insufficient evidence and runs outside retention. |
| [ ] | Ask about the current run, `/api/ask` | Preserve recent-run question behavior and fallback. Agent chat can also select a specific incident or run via scoped reads. |
| [ ] | Explain and investigate, `/api/aegis/explain` and `/api/aegis/investigate` | Dashboard buttons and agent tools with model budgets. Stream real progress where the investigator exposes it. Return citations, uncertainty and refusal reasons. |
| [ ] | Analyze code, generate understanding, build code graph, `/api/aegis/analyze`, `/api/aegis/understand`, `/api/aegis/build-code-graph` | Dashboard or agent via allowed repo IDs. Ask for repo selection when missing. Preserve saved analysis and disclose model use for the brief. |
| [ ] | Project flow, dependencies and failure simulation, state and `/api/aegis/simulate` | Dashboard and read tools. Label predictions separately from observed incidents. |
| [ ] | Mark critical purpose steps, `/api/aegis/mark-purpose` | Preview the model's suggested changes without saving them, then confirm the flow spec diff. The current method saves immediately, so split suggestion from commit in the new service. |
| [ ] | Suppress and unsuppress templates, `/api/aegis/suppress` | Confirm the template, project and reason before changing detector behavior. |
| [ ] | Draft and read fix proposals, `/api/aegis/remediate`, GET/POST `/api/aegis/proposal` | Read existing proposals directly. Confirm before starting the existing draft workflow because it can run repository code while checking a candidate fix. Keep execution isolated and surface refusal and evidence gaps. |
| [ ] | Retry a fix proposal, `/api/aegis/retry-fix` | Confirm resetting the attempt counter. A later proposal still follows its own review and budget rules. |
| [x] | Apply or revert a patch, `/api/aegis/apply-fix`, `/api/aegis/revert-fix` | Confirm the exact diff, repo and test scope for apply. Confirm the recorded backup and affected files for revert. The server resolves backup records and enforces dirty-tree checks. |
| [ ] | Record incident outcome and verify a fix, `/api/aegis/outcome`, `/api/aegis/verify-fix`, background verification | Confirm the outcome and note before recording them. Read verification results under project scope and preserve the existing background recheck. |
| [ ] | Audit report and HTML download, `/api/audit`, `/api/audit/download` | Authorized dashboard read and export. Preserve time window and sanitization. Keep the existing model call audit and add approval decisions to the operation audit. |
| [ ] | Wipe project data, `/api/aegis/wipe-project` | Explicit operator control with a project-name confirmation and exact deletion scope. No chat command executes the deletion. |
| [ ] | MCP overview, incidents, history, runs, specs and optional explanation or configured read-only HTTP tools | Keep stdio MCP working. Reuse scoped read operations in AG-UI. Expose external reads only when registered and authorized for that workspace. |

The current web API inventory comes from [app/server.py](../app/server.py), with agent reads in [aegis/mcp_server.py](../aegis/mcp_server.py) and domain behavior in [aegis/server.py](../aegis/server.py). Port attachment and the legacy demo can have different coverage from an Aegis file or connector pipeline. Keep those differences visible.

## Human approval contract

1. **Prepare.** Resolve the workspace, operation and target on the server. Store a pending approval with an opaque ID, actor, workspace, originating thread/run if applicable, normalized parameters, target revision or patch hash, and expiry. Return a review summary with the affected resources, test or model scope where relevant, and expected effects.
2. **Pause.** Publish the pending action to chat and finish the current stream. React renders the review using the approval ID. Use AG-UI interrupt/resume if the pinned Runtime and SDK support it end to end. The baseline can display the same server-backed review from a structured tool result and continue in a new run. Closing the tab or canceling a run does not approve anything. [CopilotKit HITL guide](https://docs.copilotkit.ai/human-in-the-loop)
3. **Decide.** React calls an authenticated application endpoint for approve or reject. Verify that the actor can approve the exact pending operation. Client messages, model output, shared state and tool results cannot set approval. Apply same-origin and CSRF controls when using cookie authentication.
4. **Execute once.** Atomically claim the approved action, recheck scope and target revision, then execute the saved parameters. A stale target requires a fresh review. Duplicate submissions return the recorded status. If a worker dies during an external side effect, reconcile the recorded action and actual state before retrying.
5. **Report and audit.** Expose pending, rejected, expired, executing, succeeded and failed states to the operator. Include who decided, what ran, and the outcome, without copying secrets or full log payloads into audit. Both the dashboard API and agent requests must reach the same enforcement point.

For the new application, route sensitive operations only through this enforcement point. Keep the legacy listener private and outside the gateway's public route set, or route its sensitive handlers through the same policy before sharing it. Model-backed reads can run within an authorized request and a server-side budget. An action that changes watched sources, saved policy, repositories or stored data follows the checklist's confirmation policy.

## API and event responsibilities

Keep the channels distinct and document them:

| Channel | Responsibility | Suggested contract |
|---|---|---|
| REST/JSON | Initial dashboard reads and explicit operations | Versioned `/api/v1/...`, stable schemas, structured errors |
| Existing SSE or replacement | Live state for charts/cards and source health | Named events, reconnect behavior, snapshot/version semantics |
| AG-UI SSE | One agent run: messages, tool calls/results, state updates, lifecycle | AG-UI `RunAgentInput` request and typed protocol event stream |

Avoid sending the full `AegisApp.state()` snapshot for every agent event. Define a small shared state shape for project/source/incident/run identifiers and keep bulky incident evidence in query tools. Redact log lines before the integration runtime uses them and serve bounded views of the data.

The local backend contract above uses one selected project and a single operator. Keep the Python AG-UI route private to the gateway. The hosted design will need verified actor and workspace identity for both agent and dashboard requests, plus project-scoped resource authorization.

## Delivery phases

These phases make the backend CopilotKit-ready in small, reviewable steps. The local gateway and approval flow are implemented. Hosted deployment is a separate milestone.

### Phase 0 — Contract and safety inventory (local complete)

- Document current route inputs/outputs and which routes mutate state, touch a repository, or spend model calls.
- Define project identity and lifecycle: attach, switch, detach, persisted project data, and concurrent sessions.
- Decide where the CopilotKit Runtime runs and how it authenticates users.
- Decide which operations are agent tools versus direct dashboard actions.

### Phase 1 — Backend operation API (local implemented)

- Move route behavior into service/facade methods where needed so REST, MCP, and AG-UI call the same implementation.
- Define typed request/response models and API error conventions.
- Add explicit authorization/policy hooks around writes and model calls.
- Preserve per-project storage isolation, redaction-before-storage, model budgets, and audit trail.

### Phase 2 — AG-UI adapter (local implemented)

- Implement and version the AG-UI run endpoint using the Python SDK.
- Implement a minimal read-only agent first: overview, incident/run lookup, bounded log search, evidence-based explanation.
- Stream lifecycle, assistant text, state for pending reviews, and terminal/error events. Stream per-tool progress when an operation can report it.
- Support cancellation and distinguish timeout, tool refusal, unavailable model, and internal errors.

### Phase 3 — Guarded actions (local implemented)

- Add the remaining dashboard controls and agent tools from the parity checklist after read-only behavior is stable.
- Implement the approval contract above for every operation marked Confirm.
- Bind approvals to user, project, incident, patch hash, and expiry; revalidate repo cleanliness and path at execution time.
- Emit audit entries for tool invocation, decision, result, and model budget use.

### Phase 4 — Connect the frontend

- Configure CopilotKit Runtime to route to the Aegis AG-UI endpoint.
- Keep REST/SSE for dashboard state and use AG-UI for agent runs.
- Add contract-level integration checks for supported tools and event lifecycle before building more agent workflows.
- Publish API/AG-UI schemas and a local development guide.

## Acceptance criteria for backend readiness

- Complete every parity row before replacing the current dashboard. Keep the existing CLI, MCP and local web entry points available during migration.
- Exercise the CopilotKit Runtime with one read and one reviewed action end to end. Confirm that rejection, expiry, a stale target, a cross-workspace approval and a repeated approval cannot execute the action.
- Check the legacy and new routes for alternate execution paths around approval. Confirm that closing the stream leaves the review retrievable and that a missing model key still allows deterministic reads.

- A browser client can attach/select a project, load state, and receive live state updates.
- CopilotKit can discover/connect to the configured agent and complete a run through the AG-UI endpoint.
- Agent output streams incrementally; tool calls and results are visible and correlated to the run.
- Read tools return bounded, redacted, evidence-grounded results.
- No credentials or unrestricted filesystem access are exposed to the browser.
- Write-capable tools cannot apply/revert a patch without a valid explicit approval and audit entry.
- Client disconnects/cancellation do not leave unbounded tasks or keep locks held.
- Authentication, authorization, CORS, and network exposure are defined before non-local deployment.

## Risks and decisions still needed

- **Current server concurrency:** the standard-library threaded server, mutable runtime, and pipeline locks need review before allowing simultaneous UI, MCP, and agent requests.
- **Project/session model:** `AegisApp` has a selected project/source lifecycle; decide whether one backend process serves one project or multiple isolated projects.
- **Agent semantics:** the existing investigator is a bounded, evidence-grounded helper, not automatically a general-purpose autonomous planner. Keep the initial agent focused on explicit operational workflows.
- **Fix authority:** propose, apply, and revert must remain separate steps with human approval.
- **Deployment mismatch:** `deploy/README.md` describes a multi-service supervisor configuration, while `deploy/aegis.service` starts `run.py`. Resolve this before using the documented deployment as the production target.
- **Dependency policy:** AG-UI/ASGI packages add dependencies to a project whose core currently has none. Prefer an optional integration extra unless product requirements say otherwise.

## Official references

- [CopilotKit: AG-UI protocol](https://docs.copilotkit.ai/deepagents/agentic-protocols/ag-ui)
- [CopilotKit: runtime and direct agent connection tradeoffs](https://docs.copilotkit.ai/claude-sdk-typescript/backend/copilot-runtime)
- [AG-UI protocol repository and server contract](https://github.com/ag-ui-protocol/ag-ui)
- [AG-UI Python SDK](https://github.com/ag-ui-protocol/ag-ui/tree/main/sdks/python)
- [CopilotKit Vue API reference](https://docs.copilotkit.ai/reference/vue/index) — included because the frontend framework remains a separate decision; backend protocol plan is framework-neutral.

## Repository files inspected

- `run.py`
- `app/server.py`
- `app/config.py`
- `aegis/server.py`
- `aegis/pipeline.py`
- `aegis/mcp_server.py`
- `aegis/l1_ingestion/`, `aegis/l2_normalization/`, `aegis/l3_storage/`, `aegis/l4_understanding/`, `aegis/l5_detection/`, `aegis/l6_correlation/`, `aegis/l7_reasoning/`, and `aegis/l8_action/`
- `pyproject.toml`, `requirements.txt`, `.env.example`
- `deploy/README.md`, `deploy/aegis.service`
