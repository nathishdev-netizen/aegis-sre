"""Case-file planner: turns an operator's question into blocks on screen.

The planner is rule-based so the workspace answers common questions with no
model configured. Each block is a plain dict the React workspace renders; the
same shapes back the blocks an operator pins by hand from the dashboard, so the
chat and the manual views always show one thing the same way.

A run's outcome comes from the engine's verdict when a purpose is marked.
Before that, the planner derives one from the learned step pattern: the steps
most runs share, and the step that ends a run. Derived outcomes say so.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field


LINE = re.compile(r"\s*(\S+)\s+(\S+)\s+(\S+)(.*)")
FIELD = re.compile(r"(\w+)=([^\s,]+)")
INCIDENT = re.compile(r"\bINC-\d+\b", re.IGNORECASE)
ERROR_LEVELS = {"ERROR", "FATAL", "CRITICAL"}

# Operations a chat command may prepare for review. Everything else stays a dashboard control.
AGENT_ACTIONS = {
    "attach_source", "attach_port", "combine", "detach", "analyze", "understand",
    "build_code_graph", "mark_purpose", "save_purpose", "suppress", "record_outcome",
    "draft_fix", "retry_fix", "apply_fix", "revert_fix",
}


@dataclass
class Turn:
    narration: str
    blocks: list[dict] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    presentation: dict = field(default_factory=dict)


def parse_line(text: str) -> dict | None:
    match = LINE.match(text or "")
    if not match:
        return None
    level, service, event, rest = match.groups()
    return {"level": level.upper(), "service": service, "event": event,
            "fields": dict(FIELD.findall(rest))}


def has(text: str, *words: str) -> bool:
    return any(re.search(rf"\b{re.escape(word)}", text) for word in words)


class Workspace:
    """One consistent read of the attached project, analysed for the planner."""

    def __init__(self, state: dict):
        self.state = state
        steps = sorted((state.get("spec") or {}).get("steps") or [], key=lambda s: s.get("median_rank", 0))
        self.expected = []
        for step in steps:
            parsed = parse_line(step.get("label", ""))
            if parsed and step.get("required"):
                self.expected.append({"service": parsed["service"], "event": parsed["event"],
                                      "critical": bool(step.get("critical")),
                                      "presence": round(float(step.get("presence") or 0), 2)})
        self.terminal = self.expected[-1]["event"] if self.expected else ""
        self.runs = [self.analyse(run) for run in state.get("verdicts") or []]
        self.by_id = {run["trace_id"]: run for run in self.runs}
        self.derived = any(run["derived"] for run in self.runs)

    def analyse(self, run: dict) -> dict:
        lines = []
        for step in run.get("steps") or []:
            text = step.get("text") or step.get("line") or ""
            parsed = parse_line(text) or {"level": "", "service": "", "event": "", "fields": {}}
            lines.append({"ts": step.get("ts", ""), "text": text, **parsed})
        seen = {(line["service"], line["event"]) for line in lines}
        marks = [{"event": step["event"], "service": step["service"], "critical": step["critical"],
                  "state": "ran" if (step["service"], step["event"]) in seen else "missing"}
                 for step in self.expected]
        known = {(step["service"], step["event"]) for step in self.expected}
        marks += [{"event": line["event"], "service": line["service"], "critical": False,
                   "state": "error" if line["level"] in ERROR_LEVELS else "extra"}
                  for line in lines if (line["service"], line["event"]) not in known and line["event"]]
        missing = [mark["event"] for mark in marks if mark["state"] == "missing"]
        errors = any(line["level"] in ERROR_LEVELS for line in lines)
        completed = any(line["event"] == self.terminal for line in lines)
        verdict = run.get("verdict") or "unknown"
        derived = verdict == "unknown" and bool(self.expected)
        if derived:
            verdict = ("failed" if errors else "hollow" if completed and missing
                       else "incomplete" if not completed else "achieved")
        fields = {}
        for line in lines:
            for key, value in line["fields"].items():
                fields.setdefault(key, value)
        return {"trace_id": run.get("trace_id", ""), "outcome": verdict, "derived": derived,
                "reason": "" if derived else run.get("reason", ""), "missing": missing,
                "opened_at": run.get("opened_at", ""), "duration_s": run.get("duration_s", 0),
                "marks": marks, "lines": [{"ts": l["ts"], "level": l["level"], "text": l["text"]} for l in lines],
                "fields": fields}

    def with_outcome(self, *outcomes: str) -> list[dict]:
        return [run for run in self.runs if run["outcome"] in outcomes]

    def counts(self) -> dict:
        tally: dict[str, int] = {}
        for run in self.runs:
            tally[run["outcome"]] = tally.get(run["outcome"], 0) + 1
        return tally

    def healthy(self) -> dict | None:
        return next((run for run in self.runs if run["outcome"] == "achieved"), None)

    def pattern(self, affected: list[dict]) -> list[dict]:
        """Field values every affected run shares, ranked by how rare they are elsewhere."""
        if not affected:
            return []
        ids = {run["trace_id"] for run in affected}
        others = [run for run in self.runs if run["trace_id"] not in ids and run["outcome"] == "achieved"]
        shared = set(affected[0]["fields"].items())
        for run in affected[1:]:
            shared &= set(run["fields"].items())
        rows = []
        for key, value in shared:
            if key.endswith("_id") or key in {"customer", "provider_ref"}:
                continue
            elsewhere = sum(1 for run in others if run["fields"].get(key) == value)
            share = elsewhere / len(others) if others else 0.0
            if share < 0.5:
                rows.append({"field": key, "value": value, "affected": len(affected),
                             "others": elsewhere, "others_total": len(others)})
        return sorted(rows, key=lambda row: row["others"] / max(row["others_total"], 1))[:3]


def strip(run: dict) -> dict:
    return {key: run[key] for key in ("trace_id", "outcome", "derived", "missing", "opened_at", "marks")}


def incident_title(incident: dict) -> str:
    signals = incident.get("signals") or []
    cause = next((s for s in signals if s.get("id") == incident.get("ranked_cause")), signals[0] if signals else {})
    evidence = (cause.get("evidence") or [""])[0]
    parsed = parse_line(evidence)
    if parsed:
        detail = " ".join(f"{k}={v}" for k, v in parsed["fields"].items() if k in {"reason", "status"})
        return f"{parsed['event']} in {parsed['service']}" + (f" ({detail})" if detail else "")
    return cause.get("metric") or f"Incident {incident.get('id', '')}"


def incident_row(incident: dict) -> dict:
    return {"id": incident.get("id", ""), "severity": incident.get("severity", ""),
            "status": incident.get("status", ""), "opened_at": incident.get("opened_at", ""),
            "title": incident_title(incident)}


def incident_block(incident: dict) -> dict:
    return {"kind": "incident", **incident_row(incident), "cause_why": incident.get("cause_why") or [],
            "blast_radius": incident.get("blast_radius") or {},
            "timeline": [{"ts": t.get("ts", ""), "detail": t.get("detail", "")}
                         for t in incident.get("timeline") or []][:8]}


def followups(*items: tuple[str, str]) -> dict:
    return {"kind": "followups", "items": [{"label": label, "prompt": prompt} for label, prompt in items]}


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def suggested_questions(state: dict, sources: list[str], connectors: list[dict]) -> dict:
    """Offer supported read-only questions from backend state, without a model call."""
    def question(label, prompt):
        return {"label": label, "prompt": prompt}

    inventory = question("What are we watching?", "What are we watching?")
    overview = question("Summarize the workspace", "overview")
    report = question("Draft a report for the team", "Write a report for the team")
    if not state.get("attached"):
        defaults = ([question("Show connected sources", "List connected sources")] if connectors else [])
        defaults += [question(f"Watch {source}", f"watch {source}") for source in sources[:3]]
        return {"default": defaults, "runs": {}, "incidents": {}}
    incidents = state.get("incidents") or []
    defaults = [inventory, overview, question("Show incidents", "incidents")]
    if incidents:
        latest = incidents[-1]["id"]
        defaults.append(question(f"Inspect {latest}", f"incident {latest}"))
    defaults.append(report)
    runs = {run["trace_id"]: [question("Inspect this run", f"run {run['trace_id']}"), *defaults[:2], report]
            for run in state.get("verdicts") or []}
    scoped = {}
    for incident in incidents:
        key = incident["id"]
        choices = [question(f"Inspect {key}", f"incident {key}")]
        if (state.get("model") or {}).get("available"):
            choices.append(question(f"Investigate {key}", f"investigate {key}"))
        scoped[key] = [*choices, inventory, overview, report]
    return {"default": defaults, "runs": runs, "incidents": scoped}


class Planner:
    def __init__(self, agent, prompt: str, focus: dict, allow_model: bool = True):
        self.agent = agent
        self.prompt = prompt.strip()
        self.low = self.prompt.lower()
        self.focus = focus if isinstance(focus, dict) else {}
        self.allow_model = allow_model
        self.steps: list[dict] = []

    def did(self, label: str, detail: str = "") -> None:
        """Record a step the planner actually took, shown to the operator as the answer's trail."""
        self.steps.append({"label": label, "detail": detail})

    # Commands that prepare a review run outside the read lock: prepare() takes it itself.
    def command(self) -> Turn | None:
        command, _, argument = self.prompt.partition(" ")
        argument = argument.strip()
        if command == "watch":
            pending = self.agent.prepare("attach_source", {"source_id": argument})
            return Turn(f"I prepared a request to watch {argument}. Review it to start.",
                        [{"kind": "review", "approval_id": pending["id"], "operation": "attach_source",
                          "summary": f"Watch {argument}"}], {"pending_approval": pending})
        if command == "action":
            operation, _, raw = argument.partition(" ")
            if operation not in AGENT_ACTIONS:
                return Turn("Use the dashboard control for this operation.")
            try:
                args = json.loads(raw) if raw else {}
            except ValueError:
                args = None
            if not isinstance(args, dict):
                return Turn("Provide the action parameters as a JSON object.")
            pending = self.agent.prepare(operation, args)
            return Turn(f"I prepared the {operation.replace('_', ' ')} request for your review.",
                        [{"kind": "review", "approval_id": pending["id"], "operation": operation,
                          "summary": operation.replace("_", " ")}], {"pending_approval": pending})
        return None

    def plan(self) -> Turn:
        prepared = self.command()
        if prepared:
            return prepared
        with self.agent.operation():
            engine = self.agent.engine
            if self.source_question():
                state = engine.state() if engine.pipeline is not None else {"attached": False}
                return self.source_status(state)
            if engine.pipeline is None:
                return self.no_source()
            self.ws = Workspace(engine.state())
            ws = self.ws
            events = (ws.state.get("stats") or {}).get("events")
            self.did(f"Read {plural(len(ws.runs), 'run')} from {ws.state.get('project') or 'the source'}" if ws.runs
                     else "Read the current source's retained telemetry",
                     f"{events} events" if events else "")
            if ws.expected:
                self.did(f"Learned the usual {len(ws.expected)}-step flow", f"ending at {ws.terminal}")
            focus = self.focus.get("run_id") or self.focus.get("incident_id")
            if focus:
                self.did(f"Noted you have {focus} open")
            turn = self.route()
            turn.blocks.insert(0, {"kind": "activity", "steps": self.steps})
            return turn

    def no_source(self) -> Turn:
        sources = list(self.agent.sources)
        connectors = self.agent.engine.providers()["providers"]
        names = ", ".join(row["name"] for row in connectors)
        return Turn("Nothing is being watched yet. " + (
                    f"Configured connectors: {names}. Open Sources to review and start one."
                    if connectors else "Choose a source and I'll start reading it."),
                    [{"kind": "sources", "sources": sources}, *self.connector_blocks(connectors),
                     followups(*[(f"Watch {name}", f"watch {name}") for name in sources[:3]])])

    def source_question(self) -> bool:
        # Connection state is factual metadata, not a search for words in application logs.
        low = self.low
        if has(low, "fail", "error", "incident", "run", "report", "fix", "why"):
            return False
        return bool(re.search(r"\b(?:what|which|list|show)\b", low) and re.search(
            r"\b(?:sources?|connectors?|connections?|watching|watched|monitoring|monitored|connected)\b", low)
            or re.search(r"^(?:is|are)\b.*\b(?:connected|watching|active)\b", low))

    @staticmethod
    def connector_blocks(connectors: list[dict]) -> list[dict]:
        if not connectors:
            return []
        # Inventory contains only public metadata; credentials and provider commands never enter chat.
        return [{"kind": "data", "title": "Saved connections", "value": [
            {"Name": row.get("name", ""), "Type": {"opik": "Opik", "signoz": "SigNoz", "mcp": "MCP"}.get(row.get("kind"), row.get("kind", "")),
             "Status": row.get("status") or "Not checked yet"} for row in connectors]},
            {"kind": "solution", "title": "Manage sources", "steps": [
                {"title": "Choose a connector", "text": "Review and start or stop watching from Sources.",
                 "link": "/sources", "link_label": "Open Sources"}]}]

    def source_status(self, state: dict) -> Turn:
        if not state.get("attached"):
            return self.no_source()
        source = state.get("source") or {}
        events = (state.get("stats") or {}).get("events", 0)
        connectors = self.agent.engine.providers()["providers"]
        name = source.get("name") or state.get("project") or "the selected source"
        connector = next((row for row in connectors if row.get("name") == source.get("name")), {})
        service = source.get("service") or "all services"
        lead = f"I'm watching {service} in {name}." if source.get("kind") == "connector" else f"I'm watching logs from {name}."
        health = "Connected" if source.get("healthy") is True else "Needs attention" if source.get("healthy") is False else "Not checked yet"
        values = {"Source": name, "Connection": {"opik": "Opik", "signoz": "SigNoz", "mcp": "MCP"}.get(connector.get("kind"),
                  {"file": "Local log file", "port": "Local service", "connector": "Connector"}.get(source.get("kind"), "Log source")),
                  "Status": health, "Log entries read": events}
        if source.get("kind") == "connector":
            values["Services"] = service
        detail = (f"The connection needs attention: {source.get('detail') or 'new logs are not arriving as expected'}."
                  if source.get("healthy") is False else "New logs appear as they arrive.")
        inventory = self.connector_blocks(connectors) if re.search(r"\b(?:list|show)\b.*\b(?:connectors|connections)\b", self.low) else []
        return Turn(lead, [{"kind": "activity", "steps": [
            {"label": "Read the active source and configured connectors", "detail": "No model call"}]},
            {"kind": "finding", "title": lead, "tone": "warn" if source.get("healthy") is False else ""},
            {"kind": "data", "title": "What we're watching", "value": values},
            {"kind": "explanation", "text": detail},
            *inventory, followups(("Summarize the workspace", "overview"))])

    def target_run(self) -> str:
        known = {run_id.upper(): run_id for run_id in self.ws.by_id}
        for token in re.findall(r"[\w:-]+", self.prompt):
            if token.upper() in known:
                return known[token.upper()]
        focused = self.focus.get("run_id") or ""
        if focused in self.ws.by_id and (has(self.low, "this", "it", "why", "explain", "fix", "here")
                                        or self.prompt.split(" ")[0] == "run"):
            return focused
        return ""

    def target_incident(self) -> str:
        match = INCIDENT.search(self.prompt)
        if match:
            return match.group(0).upper()
        if self.focus.get("incident_id") and has(self.low, "this", "it", "why", "explain", "fix", "here", "cause"):
            return str(self.focus["incident_id"])
        return ""

    def route(self) -> Turn:
        low, word = self.low, self.prompt.split(" ")[0].lower()
        run_id, incident_id = self.target_run(), self.target_incident()
        if has(low, "report", "handoff", "write up", "write this", "summary for", "postmortem", "post-mortem"):
            return self.report()
        from atandra.workspace import page_query
        page = page_query(self.prompt, self.ws.state, self.focus,
                          {run["trace_id"]: run["outcome"] for run in self.ws.runs}) if not (run_id or incident_id) else None
        if page is not None:
            self.did("Queried the retained page data", "Read-only; display changes do not change the source")
            return Turn(*page)
        if has(low, "fix", "solution", "resolve", "solve", "remediat", "what should", "how do i", "next step"):
            if incident_id and not run_id:
                return self.incident(incident_id)
            return self.hollow(run_id=run_id)
        if word in {"explain", "investigate"} and incident_id:
            return self.incident(incident_id, model=word if self.allow_model else "")
        if run_id:
            return self.run(run_id)
        if incident_id:
            return self.incident(incident_id)
        if has(low, "hollow", "without", "missing", "never", "skipp", "silent", "didn't", "did not", "reserv"):
            return self.hollow()
        if has(low, "fail", "error", "declin", "broke", "crash"):
            return self.failures()
        if word == "incidents" or has(low, "incident", "alert", "problem", "issue"):
            return self.incidents()
        if word == "overview" or has(low, "status", "overview", "going on", "happening", "health",
                                     "how are", "how is", "everything") or low in {"summary", "summarize", "summarise"} or re.search(
                r"\b(?:summari[sz]e|summary(?: of)?)\s+(?:(?:the|our|current|this)\s+)?(?:workspace|source|system|project|everything|status|logs)\b", low):
            return self.overview()
        if word in {"history", "simulate"}:
            return self.passthrough(word)
        return self.answer()

    # Views

    def stats(self) -> dict:
        counts = self.ws.counts()
        incidents = self.ws.state.get("incidents") or []
        return {"kind": "stats", "items": [
            {"label": "Runs seen", "value": len(self.ws.runs), "link": "/runs"},
            {"label": "Completed without a usual step", "value": counts.get("hollow", 0),
             "tone": "warn" if counts.get("hollow") else "", "prompt": "Which runs completed without a usual step?"},
            {"label": "Failed", "value": counts.get("failed", 0), "tone": "bad" if counts.get("failed") else "",
             "prompt": "Show failed runs"},
            {"label": "Open incidents", "value": sum(1 for i in incidents if i.get("status") != "resolved"),
             "link": "/incidents"},
        ]}

    def derived_note(self) -> str:
        return ("Outcomes are derived from the steps most runs share, because no purpose is marked yet."
                if self.ws.derived else "")

    def overview(self) -> Turn:
        ws = self.ws
        hollow, failed = ws.with_outcome("hollow"), ws.with_outcome("failed")
        incidents = ws.state.get("incidents") or []
        project = ws.state.get("project") or "this source"
        counts = ws.counts()
        if ws.runs:
            self.did("Read the available run outcomes", ", ".join(f"{n} {k}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])))
        else:
            self.did("Checked run outcomes", "No run verdicts available yet")
        if incidents:
            self.did(f"Checked {plural(len(incidents), 'incident')}",
                     f"{sum(1 for i in incidents if i.get('status') != 'resolved')} open")
        if hollow:
            lead = (f"{plural(len(hollow), 'run')} in {project} completed without "
                    f"{hollow[0]['missing'][0]}. Nothing errored, so no alert fired.")
        elif failed:
            lead = f"{plural(len(failed), 'run')} in {project} failed."
        elif not ws.runs:
            events = (ws.state.get("stats") or {}).get("events", 0)
            lead = f"{project} has received {events} {'log entry' if events == 1 else 'log entries'}. Run results aren't available yet."
        elif any(run["outcome"] != "achieved" for run in ws.runs):
            lead = f"{project} has {plural(len(ws.runs), 'run')}; some outcomes are still incomplete or unknown."
        else:
            lead = f"All {len(ws.runs)} runs in {project} completed the usual steps."
        blocks = [{"kind": "finding", "tone": "warn" if hollow else "bad" if failed else "good" if ws.runs and all(r["outcome"] == "achieved" for r in ws.runs) else "",
                   "title": lead, "detail": self.derived_note()}, self.stats()]
        problems = hollow + failed
        if problems:
            blocks.append({"kind": "runs", "title": "Runs that need a look", "expected": ws.expected,
                           "runs": [strip(run) for run in problems[:8]]})
        if incidents:
            blocks.append({"kind": "incidents", "items": [incident_row(i) for i in incidents[::-1][:4]]})
        blocks.append(followups(*[item for item in (
            ("Why are these runs hollow?", "Which runs completed without a usual step?") if hollow else None,
            ("Show failed runs", "Show failed runs") if failed else None,
            ("Write a report", "Write a report for the team"),
        ) if item]))
        return Turn(lead, blocks)

    def hollow(self, run_id: str = "") -> Turn:
        ws = self.ws
        hollow = ws.with_outcome("hollow")
        if run_id and ws.by_id[run_id]["outcome"] != "hollow":
            return self.run(run_id)
        completed_runs = ws.with_outcome("hollow", "achieved")
        self.did(f"Checked {plural(len(completed_runs), 'completed run')} for skipped steps",
                 f"{len(hollow)} skipped one" if hollow else "none skipped a step")
        if not hollow:
            return Turn("Every completed run went through the usual steps.",
                        [{"kind": "finding", "tone": "good", "title": "No run completed while skipping a usual step.",
                          "detail": self.derived_note()}, self.stats(),
                         followups(("Show failed runs", "Show failed runs"), ("Summarize the workspace", "overview"))])
        step = hollow[0]["missing"][0]
        same = [run for run in hollow if step in run["missing"]]
        completed = len(ws.with_outcome("hollow", "achieved"))
        lead = (f"{plural(len(same), 'run')} of {completed} completed without {step}. "
                f"Each returned success, so nothing alerted.")
        pattern = ws.pattern(same)
        self.did("Grouped them by the missing step", f"{plural(len(same), 'run')} skipped {step}")
        self.did("Looked for what the affected runs share",
                 ", ".join(f"{p['field']}={p['value']}" for p in pattern) if pattern
                 else "no field value sets them apart from healthy runs")
        blocks = [{"kind": "finding", "tone": "warn", "title": lead, "detail": self.derived_note()},
                  {"kind": "runs", "title": f"Runs that completed without {step}", "expected": ws.expected,
                   "runs": [strip(run) for run in same]}]
        healthy = ws.healthy()
        if healthy:
            self.did(f"Compared {same[0]['trace_id']} with {healthy['trace_id']}", "a run that completed every step")
            blocks.append({"kind": "compare", "left": strip(same[0]), "right": strip(healthy),
                           "expected": ws.expected})
        if pattern:
            blocks.append({"kind": "pattern", "title": f"What the runs without {step} have in common",
                           "rows": pattern})
        blocks.append({"kind": "evidence", "title": "Log lines behind this",
                       "lines": [line["text"] for run in same[:2] for line in run["lines"]][:12]})
        blocks.append(self.solution_for_step(step, same, pattern))
        blocks.append(followups((f"Open {same[0]['trace_id']}", f"run {same[0]['trace_id']}"),
                                ("Write a report", "Write a report for the team")))
        return Turn(lead, blocks)

    def solution_for_step(self, step: str, runs: list[dict], pattern: list[dict]) -> dict:
        model = bool((self.ws.state.get("model") or {}).get("available"))
        steps = []
        if pattern:
            row = pattern[0]
            steps.append({"title": f"Trace the {step} call for {row['field']}={row['value']}",
                          "text": (f"All {row['affected']} affected runs had {row['field']}={row['value']}; "
                                   f"{row['others']} of {row['others_total']} healthy runs did. "
                                   "Start with the branch that decides whether the call is made."),
                          "link": f"/runs/{runs[0]['trace_id']}"})
        events = [item["event"] for item in self.ws.expected]
        if step in events:
            index = events.index(step)
            before = events[index - 1] if index else "the start of the run"
            after = events[index + 1] if index + 1 < len(events) else "the end of the run"
            steps.append({"title": f"Find what decides whether {step} runs",
                          "text": f"It normally happens between {before} and {after}. Look there for a branch "
                                  "that skips the call or an error that is caught and dropped.",
                          "link": f"/runs/{runs[0]['trace_id']}", "link_label": f"Open {runs[0]['trace_id']}"})
        steps.append({"title": f"Make {step} a step every run must have",
                      "text": "Then each run that skips it is judged hollow and raises an incident.",
                      **({"action": {"operation": "mark_purpose", "label": "Draft purpose steps"}} if model
                         else {"link": "/project", "link_label": "Open Project"})})
        steps.append({"title": "Check the money already taken",
                      "text": f"{plural(len(runs), 'customer')} paid for orders no warehouse will ship: "
                              + ", ".join(run["trace_id"] for run in runs[:6]) + "."})
        self.did(f"Drafted {plural(len(steps), 'next step')}")
        return {"kind": "solution", "title": "What to do", "steps": steps}

    def failures(self) -> Turn:
        failed = self.ws.with_outcome("failed")
        if not failed:
            return Turn("No run failed.", [self.stats(), followups(("Summarize the workspace", "overview"))])
        errors = [line["text"] for run in failed for line in run["lines"] if line["level"] in ERROR_LEVELS]
        self.did(f"Collected the errors from {plural(len(failed), 'failed run')}", plural(len(errors), "error line"))
        lead = f"{plural(len(failed), 'run')} failed. The first error: {(parse_line(errors[0]) or {}).get('event', 'unknown')}."
        return Turn(lead, [
            {"kind": "finding", "tone": "bad", "title": lead, "detail": ""},
            {"kind": "runs", "title": "Failed runs", "expected": self.ws.expected, "runs": [strip(r) for r in failed]},
            {"kind": "evidence", "title": "Errors", "lines": errors[:10]},
            followups((f"Open {failed[0]['trace_id']}", f"run {failed[0]['trace_id']}"),
                      ("Show incidents", "incidents")),
        ])

    def incidents(self) -> Turn:
        incidents = self.ws.state.get("incidents") or []
        if not incidents:
            return Turn("No incidents so far.", [self.stats(), followups(("Summarize the workspace", "overview"))])
        open_ = [i for i in incidents if i.get("status") != "resolved"]
        self.did(f"Listed {plural(len(incidents), 'incident')}", f"{len(open_)} open")
        lead = (f"{plural(len(incidents), 'incident')}, {len(open_)} still open." if open_
                else f"{plural(len(incidents), 'incident')}, all resolved.")
        latest = incidents[-1]["id"]
        return Turn(lead, [{"kind": "incidents", "items": [incident_row(i) for i in incidents[::-1][:12]]},
                           followups((f"Explain {latest}", f"incident {latest}"))])

    def incident(self, incident_id: str, model: str = "") -> Turn:
        incident = next((i for i in self.ws.state.get("incidents") or [] if i.get("id") == incident_id), None)
        if incident is None:
            return Turn(f"I can't find {incident_id} in the recent incidents.",
                        [followups(("Show incidents", "incidents"))])
        row = incident_row(incident)
        traces = sorted({s.get("trace_id") for s in incident.get("signals") or [] if s.get("trace_id")})
        evidence = [line for s in incident.get("signals") or [] for line in s.get("evidence") or []]
        blocks = [incident_block(incident)]
        self.did(f"Opened {incident_id}", f"{plural(len(incident.get('signals') or []), 'signal')}, "
                                          f"{plural(len(traces), 'run')} involved")
        if model:
            self.did(f"Asked the model to {model} it", "uses the model budget")
            result = (self.agent.engine.investigate if model == "investigate" else self.agent.engine.explain)(incident_id)
            hypothesis = result.get("hypothesis") if isinstance(result, dict) else None
            if isinstance(hypothesis, dict):
                blocks.append({"kind": "answer", "source": "model",
                               "text": hypothesis.get("statement") or hypothesis.get("diagnosis") or hypothesis.get("summary") or "",
                               "evidence": hypothesis.get("evidence_refs") or hypothesis.get("evidence") or []})
            else:
                blocks.append({"kind": "finding", "tone": "", "title": "The model could not explain this incident.",
                               "detail": str((result or {}).get("detail") or "Configure a model to get an explanation.")})
        runs = [strip(self.ws.by_id[t]) for t in traces if t in self.ws.by_id]
        if runs:
            blocks.append({"kind": "runs", "title": "Runs involved", "expected": self.ws.expected, "runs": runs})
        if evidence:
            blocks.append({"kind": "evidence", "title": "Signals", "lines": evidence[:10]})
        steps = [{"title": f"Open {t}", "text": "See every step of the run that triggered it.", "link": f"/runs/{t}"}
                 for t in traces[:1]]
        if self.agent.repos:
            steps.append({"title": "Draft a code fix", "text": "The failure is reproduced first, then a patch is proposed.",
                          "action": {"operation": "draft_fix", "label": "Draft a fix",
                                     "args": {"incident_id": incident_id, "repo_id": next(iter(self.agent.repos))}}})
        if not model:
            steps.append({"title": "Ask the model for a diagnosis", "text": "Uses the configured model budget.",
                          "prompt": f"explain {incident_id}"})
        steps.append({"title": "Record whether the fix worked", "text": "Future advice is graded against this.",
                      "action": {"operation": "record_outcome", "label": "Record outcome",
                                 "args": {"incident_id": incident_id}}})
        self.did(f"Drafted {plural(len(steps), 'next step')}")
        blocks.append({"kind": "solution", "title": "What to do", "steps": steps})
        blocks.append(followups(("Write a report", "Write a report for the team")))
        return Turn(f"{incident_id}: {row['title']}, {row['severity'] or 'unrated'}, {row['status'] or 'open'}.", blocks)

    def run(self, run_id: str) -> Turn:
        run = self.ws.by_id[run_id]
        outcome = run["outcome"]
        self.did(f"Walked through {run_id}", f"{plural(len(run['lines']), 'log line')}, "
                 + (f"skipped {', '.join(run['missing'])}" if run["missing"] else "no usual step skipped"))
        lead = {
            "hollow": f"{run_id} completed without {', '.join(run['missing'])}.",
            "failed": f"{run_id} failed.",
            "incomplete": f"{run_id} hasn't finished, or stopped before {self.ws.terminal}.",
            "achieved": f"{run_id} went through every usual step.",
        }.get(outcome, f"{run_id}: {outcome}.")
        blocks = [{"kind": "finding", "tone": {"hollow": "warn", "failed": "bad", "achieved": "good"}.get(outcome, ""),
                   "title": lead, "detail": run["reason"] or self.derived_note()},
                  {"kind": "run", **strip(run), "lines": run["lines"], "expected": self.ws.expected}]
        healthy = self.ws.healthy()
        if healthy and outcome != "achieved":
            self.did(f"Compared it with {healthy['trace_id']}", "a run that completed every step")
            blocks.append({"kind": "compare", "left": strip(run), "right": strip(healthy), "expected": self.ws.expected})
        if outcome == "hollow":
            same = [r for r in self.ws.with_outcome("hollow") if run["missing"][0] in r["missing"]]
            blocks.append(self.solution_for_step(run["missing"][0], same, self.ws.pattern(same)))
        blocks.append(followups(("Other runs like this", "Which runs completed without a usual step?" if outcome == "hollow"
                                 else "Show failed runs"), ("Write a report", "Write a report for the team")))
        return Turn(lead, blocks)

    def report(self) -> Turn:
        ws = self.ws
        project = ws.state.get("project") or "the current source"
        hollow, failed = ws.with_outcome("hollow"), ws.with_outcome("failed")
        incidents = ws.state.get("incidents") or []
        summary = (f"{len(ws.runs)} runs read from {project}. {len(hollow)} completed without a usual step, "
                   f"{len(failed)} failed and {len(incidents)} incidents were raised.")
        if not ws.runs:
            events = (ws.state.get("stats") or {}).get("events", len(ws.state.get("events") or []))
            summary = (f"{events} log entries have been read from {project}. Run results aren't available yet. "
                       f"{len(incidents)} incidents are recorded.")
        sections = [{"heading": "Summary", "body": summary}]
        if hollow:
            step = hollow[0]["missing"][0]
            pattern = ws.pattern([r for r in hollow if step in r["missing"]])
            sections.append({"heading": "Completed without a usual step",
                             "body": "These returned success but skipped a step most runs take.",
                             "bullets": [f"{r['trace_id']} at {r['opened_at']}: missing {', '.join(r['missing'])}" for r in hollow]})
            if pattern:
                sections.append({"heading": "What they have in common", "bullets": [
                    f"{p['field']}={p['value']}: all {p['affected']} affected runs, {p['others']} of {p['others_total']} healthy runs"
                    for p in pattern]})
            solution = self.solution_for_step(step, hollow, pattern)
            sections.append({"heading": "Recommended next steps", "bullets": [s["title"] for s in solution["steps"]]})
        if failed:
            sections.append({"heading": "Failed runs", "bullets": [
                f"{r['trace_id']} at {r['opened_at']}: " + next((l["text"].split(None, 2)[-1] for l in r["lines"]
                                                                if l["level"] in ERROR_LEVELS), "error") for r in failed]})
        if incidents:
            sections.append({"heading": "Incidents", "bullets": [
                f"{i['id']} ({i.get('severity') or 'unrated'}, {i.get('status') or 'open'}): {incident_title(i)}"
                for i in incidents[::-1][:10]]})
        if ws.derived:
            sections.append({"heading": "Method", "body": self.derived_note()})
        self.did(f"Wrote {plural(len(sections), 'section')}", ", ".join(s["heading"] for s in sections))
        return Turn(f"Here's a report on {project}. Add anything else from the workspace with Add to report.",
                    [{"kind": "report", "title": f"{project}: run health report",
                      "generated_at": time.strftime("%Y-%m-%d %H:%M"), "sections": sections}])

    def passthrough(self, word: str) -> Turn:
        argument = self.prompt.partition(" ")[2].strip()
        if word == "history":
            result = self.agent.history(argument)
        else:
            result = self.agent.engine.simulate(argument)
        return Turn(f"Result for {word} {argument}.", [{"kind": "data", "title": f"{word} {argument}", "value": result}])

    def answer(self) -> Turn:
        from atandra.agent_actions import redact_runtime
        result = redact_runtime(self.agent.runtime.answer_query(self.prompt) if self.allow_model else
                                self.agent.runtime.answer_query(self.prompt, allow_model=False))
        evidence = [str(line) for line in result.get("evidence") or []][:6]
        self.did("Searched the latest run's log lines" if result.get("source") != "llm" else "Asked the model about the latest run",
                 plural(len(evidence), "matching line"))
        return Turn(result.get("answer") or "I couldn't answer that from the logs.",
                    [{"kind": "answer", "text": result.get("answer", ""), "evidence": evidence,
                      "source": result.get("source", "")},
                     followups(("Summarize the workspace", "overview"), ("Show incidents", "incidents"),
                               ("Runs that skipped a step", "Which runs completed without a usual step?"))])


def block(engine, kind: str, target: str) -> dict:
    """The planner's block for one run or incident, so a pin made by hand matches the chat's."""
    if engine.pipeline is None:
        return {"ok": False, "detail": "Attach a source first"}
    ws = Workspace(engine.state())
    if kind == "run" and target in ws.by_id:
        run = ws.by_id[target]
        return {"kind": "run", **strip(run), "lines": run["lines"], "expected": ws.expected}
    if kind == "incident":
        incident = next((i for i in ws.state.get("incidents") or [] if i.get("id") == target), None)
        if incident:
            return incident_block(incident)
    return {"ok": False, "detail": f"{target} is no longer in the recent window"}


def plan(agent, prompt: str, focus: dict | None = None, *, allow_model: bool = True) -> Turn:
    if not prompt.strip():
        return Turn("Ask about runs, incidents or evidence, or say what you want fixed.")
    turn = Planner(agent, prompt, focus or {}, allow_model=allow_model).plan()
    from atandra.presentation import choose_presentation
    turn.presentation = choose_presentation(agent, prompt, focus or {}, turn, allow_model=allow_model)
    return turn
