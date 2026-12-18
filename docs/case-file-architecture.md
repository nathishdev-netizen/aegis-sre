# Case file architecture

How the React workspace, the CopilotKit gateway and the Python Aegis service connect, how an operator's question becomes components on screen, and how the chat and the manual dashboard stay in step.

## The pieces

```text
Development                                      Production (recommended)

Browser                                           Browser
  │  same-origin /api, /api/copilotkit              │  HTTPS, session cookie
  ▼                                                 ▼
Vite dev server :5173                             Gateway (Node)  ── serves frontend/dist
  │  adds the operator token server-side            │  authenticates the user
  ▼                                                 │  CopilotKit Runtime at /api/copilotkit
Gateway (Node) :8200                                │  proxies /api/v1 with the operator token
  │  CopilotKit Runtime  /api/copilotkit             ▼
  │  allow-listed proxy  /api/v1/*                Python Aegis (FastAPI)  127.0.0.1 only
  ▼                                                 │
Python Aegis (FastAPI) :8601                        ▼
  │  /api/v1/*            operator token          Project stores, approval ledger
  │  /internal/ag-ui/aegis gateway token
  ▼
Project stores, approval ledger
```

| Piece | Owns |
|---|---|
| React workspace (`frontend/`) | Every view, the case file, the report, voice. Holds no credential. |
| Gateway (`gateway/server.ts`) | The CopilotKit Runtime that the React SDK connects to, the operator check, and an allow-listed proxy to the dashboard API. |
| Python Aegis (`aegis/agui.py`, `aegis/conversation.py`, `aegis/agent_actions.py`) | Conversation intelligence, existing analysis tools, approvals and every write. The only process that touches project data. |

## Do we need the separate gateway?

Yes, for as long as the workspace uses CopilotKit. The React SDK talks to a CopilotKit Runtime, and the Runtime ships only for Node. The SDK can point straight at an AG-UI agent, but only through a provider option named `agents__unsafe_dev_only`, so a gateway-free setup would be built on an unsupported path. The Runtime also gives us thread handling, the `/info` handshake the SDK expects, and room to add agents later without touching the browser.

What should change is its job, not its existence:

| Option | Processes in production | Trade-off |
|---|---|---|
| **Gateway as the one front door (recommended)** | Gateway + Python | It serves the built frontend, signs users in, hosts the Runtime and proxies `/api/v1`. Python listens on localhost only. Vite is a development tool and drops out. |
| Today's shape | Vite or a static host + gateway + Python | Works locally. In production it needs another proxy in front for sign-in and static files. |
| Drop CopilotKit, use `@ag-ui/client` in the browser | Python only | One process, but we lose the CopilotKit hooks and Runtime and would maintain our own client state. Revisit only if CopilotKit stops paying for itself. |

To get to the recommended shape: add static file serving with SPA fallback to the gateway, replace the shared operator token with a session after sign-in, and make `identifyUser` return the signed-in user. Python's two-token split stays: the gateway keeps using the operator token for `/api/v1` and the gateway token for AG-UI.

## How a question updates the workspace

1. The operator types or speaks in the question line (`casefile.tsx`) or the dock on a dashboard view (`agent.tsx`).
2. `useAgentContext` attaches what is on screen as `aegis_focus`: route, view identity, current filters and their revision, the open run or incident, and project.
3. CopilotKit posts the conversation to the gateway, which forwards it to `/internal/ag-ui/aegis`.
4. `conversation.respond()` supplies recent conversation history, page context and current workspace evidence to the configured model. The model chooses typed tools from `conversation_tools.py`, which call the existing backend reads and agents. Each read checks the active project and operation revision under the operations lock. The model call itself runs outside that lock.
5. Python sends a `show_presentation` decision followed by result blocks through AG-UI tool calls. Narration is a text message. Each tool call is named `show_<kind>`, with the block as its arguments and a `shown` result.
6. `toTurns()` reads the presentation decision without interpreting the prompt. Short factual answers stay in chat. Detailed results use `PageAnswer` on the existing dashboard; filter updates use its compact layout. The Ask page uses the same decision to choose a brief reply or a full case file.

The conversation model finishes with an answer, current evidence references, selected result IDs,
and a `chat` or `workspace` destination. Only actual backend result blocks can become data cards;
the model can also write report sections grounded in that evidence. Invalid tool parameters or
invented evidence IDs are rejected and can be corrected within the bounded loop. Activity updates
describe the tool work while it happens. Historical answers and log text are treated as untrusted data.

Without a configured provider key, `canvas.plan(..., allow_model=False)` remains the data-based
fallback. Provider failures and exhausted budgets cannot silently trigger another model path.
`aegis/presentation.py` still supports the legacy planner's optional `present_response` classifier;
the conversation coordinator chooses placement in its own final answer, without an extra model call.

Examples: **What are we watching?** and a simple API count stay in chat. **Show summarize logs**
updates Logs. Reports and large result sets use the main page, while chat gives a short confirmation.
**Show details on page** is an explicit user choice to expand a brief answer's existing data; it does
not recalculate the answer or make another model call. Detailed data is not repeated in both surfaces.

For page queries, `aegis/workspace.py` computes counts from backend telemetry and can emit a
`show_view_update` tool call. Its payload names the page, project, originating view identity,
filter revision and complete display filters. `frontend/src/workspace.ts` validates that payload
against a small allowlist and applies it to the same state used by manual controls. There is no
frontend prompt interpretation. An old answer cannot replace filters edited since the question,
apply after navigation, or affect a different source. Display changes need no approval; operational
changes still go through the existing approval ledger.

Log aggregation uses the bounded recent event window exposed to the UI, independent of conformance
verdicts. Opik produces several lines per invocation; the count deduplicates `trace_id` and requires
retained run-boundary evidence for that service. LLM calls count `llm.call` records separately.
Missing correlation is reported as unavailable. A supporting explanation states the window and never describes
it as an all-time provider total. Data can advance after the response: the live table keeps streaming.

Blocks travel as AG-UI rendering tool calls. These are distinct from the model's internal data/action
tool calls, which remain in Python. Standard counts and data cards stay calculated from backend data
even when the model is enabled. The React app never interprets the prompt or calls a model itself.

### Conversation setup and limits

Put the selected provider key and route in the repository-root `.env`, then restart Python:

```dotenv
AEGIS_CHAT_ENABLED=true
AEGIS_MODEL_CONVERSATION=openai:gpt-4.1
OPENAI_API_KEY=your-key
```

For Groq, use `AEGIS_MODEL_CONVERSATION=groq:openai/gpt-oss-120b` with `GROQ_API_KEY` instead.
If the route is omitted, the existing `AEGIS_PROFILE` default applies. There is no browser or gateway
model key. `AEGIS_CHAT_MAX_STEPS=6` bounds model/tool rounds per question (allowed range 2–12).
`AEGIS_CHAT_MAX_MODEL_CALLS=100` is the coordinator's process-lifetime model-call budget, separate
from the existing investigation/remediation budget. The model router audits calls and handles
provider failures. Conversation history is bounded to 12 user/assistant messages and 14,000 characters.

OpenAI tool conversations use the Responses API so reasoning models can call tools. Encrypted
continuations stay in the Python request and are sent back only to the same model, with `store=false`;
they never become UI blocks or conversation history. Groq keeps its existing Chat Completions
transport. See [OpenAI's reasoning guide](https://developers.openai.com/api/docs/guides/reasoning).

The other existing model routes remain configurable separately. To use the same OpenAI model for
incident analysis and fix drafting, set `AEGIS_MODEL_EXPLAIN_INCIDENT`,
`AEGIS_MODEL_WRITE_REPRODUCER` and `AEGIS_MODEL_WRITE_PATCH` to that same `openai:<model>` route.
The older runtime's summaries use `LOG_AGENT_MODEL=<model>` without the provider prefix.
An Opik connector key is separate from these model credentials.

Recent logs use the current UI window or up to 5,000 retained events. Incident listing reads the
latest 20 incidents; history searches return up to five archived matches. These are not complete
provider-wide or arbitrary-date analytics. A model key enables natural conversation; it does not
make unavailable historical data available.

### Capability and approval checklist

| Available after integration | Model access | Approval |
|---|---|---|
| Source status, service names, counters and registered source/repository names | `get_workspace` | Read only |
| Log search, API invocation counts, LLM-call counts | `query_logs` | Read only |
| Incident list/details, run details, archived incident search | Existing backend read tools | Read only |
| Explanation, investigation, failure simulation, proposal inspection and fix verification | Existing specialized agents/read tools | Read only; causes retain their uncertainty |
| Runtime audit and readable run/incident blocks | Existing backend reads | Read only |
| Filter the open Logs, Incidents or Runs page | `display_filters` | Display only; stale page/filter changes are rejected |
| Summaries, reports and conversational follow-ups | Existing report builder, cited results and bounded history | Read only |
| Attach/detach/combine sources, ingest, demo/reset and live brief | Existing action schema → `prepare_action` | Human review before execution |
| Analyze code, learn flow/purpose, build code graph and save purpose | Existing action schema → `prepare_action` | Human review before execution |
| Suppress incidents, record outcomes, draft/retry/apply/revert fixes | Existing action schema → `prepare_action` | Human review; existing writable-repository and patch checks remain |
| Check/discover/watch/remove providers; registered provider profiles | Existing action schema → `prepare_action` | Human review before execution |
| Repository add/update/remove/settings and connector add | Existing forms for secret-bearing input; review preparation for public actions | Human review; credentials never requested in chat |
| Project deletion | Existing action schema → `prepare_action` | Existing exact-name confirmation and human review |
| Manual dashboard controls, source discovery, pins and Handoff export | Existing React views/API | Existing behavior and review rules remain |

The model sees the public action catalogue, inspects an action's actual schema, and can prepare
one review request. It cannot approve or execute it. Preparation stops the conversation loop.
Retrying the same request reuses its review record. A source/revision change invalidates stale
reads and preparations. Secret-bearing actions open the existing form instead. Credentials remain
outside model tool results and browser bundles.

Successful display-tool instructions are retained by Python even if the model omits their IDs from
its optional result-card selection. This prevents an answer saying that a filter changed while the
table stays unchanged. The frontend still rejects updates made stale by navigation or manual edits.

### Blocks

| Kind | Shows |
|---|---|
| `presentation` | Chat or workspace, compact or full layout, and a short chat confirmation; metadata rather than a data card |
| `activity` | The steps the planner actually took, collapsed below the answer |
| `view_update` | Backend-selected display filters for Logs, Incidents or Runs; consumed by the shared view store, rather than drawn as a report |
| `explanation` | A plain-language note about the answer's scope, with an optional collapsed explanation of the technical method |
| `finding` | The headline, toned good, warn or bad, with any caveat |
| `stats` | Counts that link to a view or ask a follow-up |
| `runs` | Runs drawn as step strips: solid when a step ran, an empty outline when a usual step was skipped |
| `run` | One run's steps, with timings and raw lines |
| `compare` | An affected run beside a run that completed |
| `pattern` | Field values all affected runs share and healthy runs rarely do |
| `evidence`, `answer` | Cited log lines; a free-text answer with its evidence |
| `incidents`, `incident` | The queue; one incident's cause ranking, reach and timeline |
| `solution` | Numbered next steps. A step can open a view, ask a follow-up, or open the review dialog for an action |
| `review` | A pending approval created from chat |
| `report` | A write-up assembled from the same findings |
| `sources`, `data`, `followups` | Source choice, readable fields or result tables, suggested next questions |

Answers lead in the page response, chat preview, full conversation and Ask page. Checking steps come
after the answer as a quiet, collapsed **How I checked this** disclosure. Structured results use labeled
fields or tables through `DataView`; JSON is available only by expanding **View raw data**. Supporting
log entries and counting methods are also collapsed by default. The backend supplies the wording,
explanations and selected data; the frontend formats those values and does not interpret the question.

### Outcomes without a model

Run verdicts stay `unknown` until someone marks the purpose steps. The planner derives an outcome from the learned flow spec instead: the required steps in their usual order, with the last one as the run's end. A run that reaches the end but skipped a required step is shown as *completed, step skipped*. Derived outcomes say so on screen. On `examples/shipyard.log` this finds ORD-88409, ORD-88422 and ORD-88426, the three orders the README describes.

## How the agent acts on its own

- **It shows its work.** A collapsed trail below the answer records the steps the planner took and what each found. These are recorded as the planner runs, not written afterwards.
- **It speaks up.** The case file opens with what Aegis has noticed in the live state: runs that skipped a usual step, failed runs, open incidents. Problems that appear while you work elsewhere raise an "Aegis noticed" card with a one-click follow-up.
- **It follows through.** When you approve a request the agent made, such as watching a source, it continues by itself and reports what it now sees. Approval still happens only in the review dialog.

## How the chat and the manual dashboard stay in sync

Connection questions such as "What is being watched?" read the active source and connector inventory
directly in Python, without a model or log keyword search. The planner distinguishes a configured
connector from one actively being watched, and returns the existing render blocks for the main UI.
Connector ingestion feeds the integration's scoped runtime as well as the analysis pipeline; repeated
polls are deduplicated. Switching sources clears conversational evidence before the initial new pull,
and late polls or model summaries from the previous source are discarded. Connector health uses the
last poll result and freshness, while local files retain their file-read health checks.

Backend state also carries default and run/incident-specific question suggestions. React displays
the supplied labels and sends their prompts; it does not infer those recommendations from log text.
Model availability and actual incident/run IDs determine which questions Python offers.

- **One renderer.** The case file, the side panel, the report and the dashboard pins all draw blocks with `BlockView`. The Runs list and run pages use the same step strip as the chat (`run_strips` in the state snapshot).
- **The agent sees the screen.** The focus context goes with every question, so asking from a run page is about that run.
- **One way to act.** A solution step calls the same `action()` as a dashboard button. It opens the same form and creates the same server-side review. Chat never approves anything.
- **One report.** **Add to report** on a dashboard view asks Python for the planner's block (`/api/v1/queries/block`), so a pin made by hand is identical to the chat's. The report is kept per project in the browser.
- **One live state.** Source changes and approvals reach every view through the same `/api/v1/events` stream, whichever side started them.

## What comes next

1. **Broader live-provider acceptance.** Source status, computed counts, contextual follow-ups and in-place incident filtering passed with live `gpt-6-luna` calls on both a redacted snapshot and the connected Opik source. Expand the checks to representative investigations and authorized repositories; scripted-provider tests alone do not prove model reasoning quality.
2. **Multi-user access.** The gateway and Python API now support email/password accounts, Admin/Member roles, and project grants. Extend the current single-active-project process model before users need independent simultaneous project views.
3. **Shared reports.** Move pins from browser storage to the Python store once there are signed-in users.
