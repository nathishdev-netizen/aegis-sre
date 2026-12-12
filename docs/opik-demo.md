# Atandra demo with an Opik connector

Use this guide to demonstrate a real connected source, incident evidence, and a report in the main workspace.
The main sequence works without a model key and does not change the watched system.

## Before the demo

From the repository root:

```sh
python3 scripts/stack.py local
```

Open **http://127.0.0.1:5173**. Wait for the animated setup/reconnection screen to finish. If the stack
was already running when you updated the code, restart it once to load the new backend suggestions.

In **Sources**, confirm your Opik connector is being watched. Adding a connector only registers it;
**Watch → Review → Approve** starts reading. Do not switch to the Shipyard file for this Opik demo.
An already watched connector resumes on startup.

The source checked on **11 December 2026** was named **`paideia`**. It had 181 ingested events,
31 templates, seven signals, and four resolved incidents, with `process_event` and `summarize`
visible in the recent log window. These are observations from that session, not fixed demo totals.
The model was unavailable and no code repository was registered. Your counts and incident IDs may change.

## Five questions to copy and paste

Ask one question at a time. Brief answers stay in chat; larger results and reports appear on the
current page. Use **Show details on page** when you want a brief answer's supporting data expanded.

### 1. Confirm what is connected

```text
What are we watching?
```

**Show:** a highlighted chat answer naming what is being watched. Click **Show details on page** for
readable connection, service, health and log-count fields. Raw data is optional under **View raw data**. For this session,
the source was “streaming all of paideia.” An empty service selection means all services exposed by
that connector, within its configured Opik project/workspace scope.

**Say:** “This answer comes from the backend's actual connection state. It does not need a model.”

With a model key enabled, the conversation coordinator reads the same state and writes the answer.
Without one, the existing data-based fallback supplies it. To demonstrate natural follow-ups such as
“Explain the second incident” or “What should I investigate next?”, configure the provider in the
root `.env` as described in [the architecture guide](case-file-architecture.md#conversation-setup-and-limits).
Do not describe a successful scripted-provider test as proof of live-model answer quality.

### 2. Get an overview

```text
overview
```

**Show:** the summary, available run outcomes, and incident counts.

The checked source had events but **no available run verdicts**. The answer should say that plainly.
It must not interpret zero verdicts as all runs succeeding, or as no data being ingested.

**Say:** “Receiving records and having enough correlated evidence to judge a run are different stages.”

### 3. List the incidents

```text
incidents
```

**Show:** incident IDs, severity, status, and links. Resolved incidents are still useful demo evidence;
do not describe them as active outages. This session contained `INC-1` through `INC-4`, all resolved.

Alternative wording:

```text
Show me the current incidents
```

### 4. Open an incident and inspect evidence

```text
incident INC-4
```

Replace `INC-4` with an ID from the current incident list if needed.

**Show:** the incident's state, recorded signals, available evidence/timeline, and suggested next steps.
These are structured backend results. A basic incident view does not spend a model call.

**Say:** “We can inspect the observed evidence first. A model diagnosis is a separate, optional step.”

Do not click **Record outcome**, **Review suppression**, or fix actions during the read-only walkthrough.
Those are operational changes with their own review flow.

### 5. Build the team handoff

```text
Write a handoff for the team
```

**Show:** a report card in the main workspace, assembled from available findings and evidence.
With the Atandra brand, the saved report area is named **Handoff**.

1. Click **Add to handoff** on the generated report card.
2. Open **Handoff** in the sidebar.
3. Click **Copy as Markdown** to paste the report into your own notes or ticket.
4. **Print or save as PDF** opens the browser's print workflow if you want a file.

The draft is a deterministic summary of the available data. A model is not required for this report.
Adding it to Handoff stores it in this browser for the selected project; it does not publish it anywhere.

## Show the underlying logs

Open **Logs** from the sidebar. Use the available service, level, and text filters to inspect the
normalized records. In this session, `process_event` and `summarize` were visible in recent events.
If a filter has no matches, clear it: the UI displays a bounded recent window.

The following illustrates the shape of records actually seen, with trace IDs replaced for readability:

```text
INFO process_event run.started trace_id=<trace-id> trace=process_event
INFO process_event run.completed trace_id=<trace-id> spans=1 llm_calls=0 status=ok in 56ms
```

Depending on the spans Opik exports, the connector can also expose:

| Record or field | What it represents |
|---|---|
| `run.started` | The beginning of an Opik trace |
| Named step/span events | Work recorded inside the trace |
| `llm.call` | A recorded LLM span; model, token usage and cost appear only when supplied |
| `run.completed` / `run.failed` | The trace's recorded ending, including available error information |
| `trace_id` | Correlates records belonging to one trace |
| `thread` | A conversation/thread identifier, when exported |
| Duration | The trace/span's reported timing |

`status=ok` describes the exported trace result. It does not prove the application's intended business
operation succeeded. Trace inputs and outputs are deliberately not copied into these log lines.

## Ask the agent to work on the current page

Open **Logs**, expand the chat button, and ask:

```text
how many times summarise api called
```

The Logs page should stay visible. This brief answer stays in chat: **summarize was called
2 times in the recent logs**, with a separate note explaining the data window. It does not change your
filters. Click **Show details on page**, then expand **How this was counted** to see how entries from
the same call are grouped. To filter the actual table, ask `Show summarize logs`.
In the recorded 60-event window there were **two invocations and
six log lines**, not six API calls. Your current data may differ. The count states its retained window;
it does not query all of Opik history or depend on run verdicts being available.

Then try these one at a time:

```text
How many LLM calls for summarize?
Clear filters
Show errors
Clear filters
```

On **Incidents**, try:

```text
Show me P2 incidents
Only unresolved P2 incidents
Clear filters
```

The existing severity/status controls and table should update. In the recorded snapshot all four
incidents were resolved, so unresolved P2 correctly has no matches. On **Runs**, `Show failed runs`
updates the outcome selector; missing retained verdicts are reported honestly.

The display controls still work by hand. If you edit a filter or leave the page while a request is
running, a late answer keeps your newer view. Changing an operational setting or watching a source
still requires approval. Restart a Python backend that was already running before this update to load
the new query handling; the React dev server reloads frontend changes automatically.

## Default suggestions

The **backend** supplies the suggested questions. Click **Suggestions** on the Ask screen or in the
message bar to open them. They start collapsed; focusing or typing in the input keeps them collapsed.
For an attached source, the default set includes:

- **What are we watching?**
- **Summarize the workspace** → sends `overview`.
- **Show incidents** → sends `incidents`.
- **Inspect the latest incident**, when one exists → sends its current ID.
- **Draft a report for the team**.

On a run or incident page, suggestions use that selected ID. Model investigation is suggested only
when the backend reports a model available. Before a source is attached, suggestions offer connector
inventory and configured file choices. Starting a source still requires approval.

## Optional questions when the data/configuration supports them

| Question | Requirement | What to expect |
|---|---|---|
| `run <trace-id>` | A run ID currently available under Runs | That run's evidence and outcome. Opik UUID IDs are supported. |
| `Show failed runs` | Available run verdicts | A list based on evaluated runs; do not use it to prove there were no errors if no verdicts exist. |
| `Which runs completed without a usual step?` | Enough correlated runs to learn a usual flow | Missing-step comparisons where evidence supports them. This was not available in the checked Opik session. |
| `explain INC-4` | Configured backend model, budget, and incident evidence | A model explanation or an explicit refusal/unavailable result. |
| `investigate INC-4` | Configured backend model, budget, and incident evidence | A governed investigation with supporting evidence where available. |
| `history <keyword>` | Matching stored incident history | A structured history result; an empty result is valid. |

Model configuration belongs in the backend `.env`; see [`.env.example`](../.env.example). The Opik
connector credential grants access to Opik data. It does not automatically configure a reasoning model.
Code fix drafting additionally needs an authorized repository. Applying/reverting changes remains
subject to the backend's approval and verification rules.

## What to avoid promising in this demo

- Arbitrary free-form questions are not all equivalent to the supported structured reads. Without a
  model, the general fallback searches recent log lines and cannot provide a semantic diagnosis.
- Asking “filter the dashboard by service” without a service name is ambiguous. Use the
  controls in Logs/Incidents for that part of the demonstration.
- The current view is not the complete contents of Opik. Ingestion, retention and display windows are bounded.
- Order/stock examples belong to Shipyard sample data and should not be presented as Opik findings.
- No model key or repository was present in the checked session, so model diagnosis and code changes
  are conditional capabilities, not verified parts of this walkthrough.

## Verification record

The five basic questions, report-to-Handoff flow, Markdown copy, and Logs view passed against the live
local connector in an isolated browser session. The new suggestion payload was generated by backend
code from a redacted snapshot of that connector and checked in the browser, including clicking a
suggestion through the real AG-UI connection. Service/level/text filtering and pause/resume passed on
the recorded snapshot. Suggestion generation and Opik UUID lookup also have backend regression coverage.

The running backend must be restarted to publish the new suggestion field normally. Model diagnosis,
code modifications, and PDF export were not exercised in this walkthrough. Source configuration and
approval decisions were not changed during verification.

The conversation coordinator was additionally checked through the real React, CopilotKit and AG-UI
connection with a **scripted provider transport** and temporary backend state. That verified brief
source/count answers, follow-ups referring to previously displayed incidents, filters on the existing
page, reports without duplicate chat cards, one pending review followed by rejection, and opening
the credential form. No watched-system change was approved. This checks integration and approval
boundaries; acceptance with a real model still requires a valid provider key and model access.

On **12 December 2026**, live `gpt-6-luna` calls also passed through React → CopilotKit → AG-UI
using the redacted connected-source snapshot: source status stayed in chat; the model used backend
tools to count two `summarize` invocations, understood a follow-up asking for their six log entries,
and applied a P2 filter to the existing Incidents page. OpenAI reasoning/tool calls use the Responses
adapter. This verifies those live conversation examples; it does not certify every possible question,
full provider history, a code diagnosis, or patch execution.

After reloading the normal local stack, those same four questions also passed against the connected
Opik source itself at `http://127.0.0.1:5173`, with the source still at 181 ingested events. The P2
request changed the existing severity selector and table; it did not navigate away or create a new
case-file page. No operational request was approved during that live check.
