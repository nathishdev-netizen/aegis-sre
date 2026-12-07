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
| Python Aegis (`aegis/agui.py`, `aegis/agent_actions.py`, `aegis/canvas.py`) | Reads, the case-file planner, approvals and every write. The only process that touches project data. |

## Do we need the separate gateway?

Yes, for as long as the workspace uses CopilotKit. The React SDK talks to a CopilotKit Runtime, and the Runtime ships only for Node. The SDK can point straight at an AG-UI agent, but only through a provider option named `agents__unsafe_dev_only`, so a gateway-free setup would be built on an unsupported path. The Runtime also gives us thread handling, the `/info` handshake the SDK expects, and room to add agents later without touching the browser.

What should change is its job, not its existence:

| Option | Processes in production | Trade-off |
|---|---|---|
| **Gateway as the one front door (recommended)** | Gateway + Python | It serves the built frontend, signs users in, hosts the Runtime and proxies `/api/v1`. Python listens on localhost only. Vite is a development tool and drops out. |
| Today's shape | Vite or a static host + gateway + Python | Works locally. In production it needs another proxy in front for sign-in and static files. |
| Drop CopilotKit, use `@ag-ui/client` in the browser | Python only | One process, but we lose the CopilotKit hooks and Runtime and would maintain our own client state. Revisit only if CopilotKit stops paying for itself. |

To get to the recommended shape: add static file serving with SPA fallback to the gateway, replace the shared operator token with a session after sign-in, and make `identifyUser` return the signed-in user. Python's two-token split stays: the gateway keeps using the operator token for `/api/v1` and the gateway token for AG-UI.

## How a question becomes a case file

1. The operator types or speaks in the question line (`casefile.tsx`) or the dock on a dashboard view (`agent.tsx`).
2. `useAgentContext` attaches what is on screen as `aegis_focus`: the route, the open run or incident, and the project.
3. CopilotKit posts the conversation to the gateway, which forwards it to `/internal/ag-ui/aegis`.
4. `canvas.plan()` reads the project once, under the operations lock, and decides what to show. Explicit IDs beat the focus. "Why did this fail?" on `/runs/ORD-88415` resolves to that run.
5. Python streams one line of narration as a text message, then **each block as an AG-UI tool call** named `show_<kind>`, with the block as its arguments and a `shown` result.
6. `toTurns()` folds the messages into turns, and `BlockView` draws each block by kind. The case file shows one turn at a time. The side panel on dashboard views shows the whole thread.

Blocks travel as tool calls on purpose. A model planner (below) produces them with ordinary tool calling, and the frontend doesn't change.

### Blocks

| Kind | Shows |
|---|---|
| `activity` | The steps the planner actually took, with real counts, shown as a trail at the top of the answer |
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
| `sources`, `data`, `followups` | Source choice, raw results, suggested next questions |

### Outcomes without a model

Run verdicts stay `unknown` until someone marks the purpose steps. The planner derives an outcome from the learned flow spec instead: the required steps in their usual order, with the last one as the run's end. A run that reaches the end but skipped a required step is shown as *completed, step skipped*. Derived outcomes say so on screen. On `examples/shipyard.log` this finds ORD-88409, ORD-88422 and ORD-88426, the three orders the README describes.

## How the agent acts on its own

- **It shows its work.** Every answer opens with the trail of steps the planner took and what each found. These are recorded as the planner runs, not written afterwards.
- **It speaks up.** The case file opens with what Aegis has noticed in the live state: runs that skipped a usual step, failed runs, open incidents. Problems that appear while you work elsewhere raise an "Aegis noticed" card with a one-click follow-up.
- **It follows through.** When you approve a request the agent made, such as watching a source, it continues by itself and reports what it now sees. Approval still happens only in the review dialog.

## How the chat and the manual dashboard stay in sync

- **One renderer.** The case file, the side panel, the report and the dashboard pins all draw blocks with `BlockView`. The Runs list and run pages use the same step strip as the chat (`run_strips` in the state snapshot).
- **The agent sees the screen.** The focus context goes with every question, so asking from a run page is about that run.
- **One way to act.** A solution step calls the same `action()` as a dashboard button. It opens the same form and creates the same server-side review. Chat never approves anything.
- **One report.** **Add to report** on a dashboard view asks Python for the planner's block (`/api/v1/queries/block`), so a pin made by hand is identical to the chat's. The report is kept per project in the browser.
- **One live state.** Source changes and approvals reach every view through the same `/api/v1/events` stream, whichever side started them.

## What comes next

1. **A model planner.** When a model is configured, let it call the existing reads (`overview`, `incidents`, `run`, `investigate`, `history`, `proposal`) as tools, with the conversation history, and answer with the same `show_*` blocks. Keep the rule-based planner as the fallback and for tests.
2. **The production front door** described above.
3. **Shared reports.** Move pins from browser storage to the Python store once there are signed-in users.
