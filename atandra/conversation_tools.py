"""Typed access to existing SRE capabilities. No tool can approve an action."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from atandra.agent_actions import SECRET_ACTIONS
from atandra.canvas import Planner, Turn, Workspace, incident_block, incident_row
from atandra.workspace import FILTERS, incident_search_text, matching_logs, trace_invocations


class LogQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    service: str = Field(default="", max_length=200)
    level: str = Field(default="", max_length=20)
    text: str = Field(default="", max_length=200)
    metric: Literal["lines", "calls", "model_calls"] = "lines"
    window: Literal["visible", "retained"] = "visible"
    limit: int = Field(default=30, ge=1, le=100)


class DisplayQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    page: Literal["/logs", "/incidents", "/runs"]
    filters: dict[str, str]


READS = {
    "incidents": "Read the latest 20 retained incidents. This is not a complete historical time range.",
    "incident": "Read a specific incident, its evidence, timeline and hypotheses.",
    "run": "Read the retained log entries of one trace/run ID, even without a verdict.",
    "history": "Search archived incidents by cause/diagnosis words. Returns up to five matches, not all incidents in a week.",
    "explain": "Ask the existing governed explanation agent about one incident; its hypothesis must retain its uncertainty.",
    "investigate": "Run the existing bounded investigation agent on one incident using its evidence/code tools.",
    "simulate": "Read the simulated impact of a service or dependency failure.",
    "verify_fix": "Check observed fix results without applying or reverting any patch.",
    "proposal": "Inspect an existing fix proposal; this does not apply it.",
    "audit": "Read a bounded retained runtime audit/report for its supported window.",
    "block": "Get the backend's display block for a run or incident (kind is run or incident, target is its ID).",
}
LABELS = {"get_workspace": "Reading the current workspace", "query_logs": "Checking the logs",
          "display_filters": "Preparing the page filters", "build_report": "Preparing the report",
          "get_action_schema": "Checking the action parameters", "prepare_action": "Preparing a review request",
          "open_action_form": "Preparing the input form"}


def tool(name, description, schema):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": schema}}


def object_schema(properties=None, required=None):
    return {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}


class Tools:
    def __init__(self, agent, focus, request_key, allow_actions=True, actor=None):
        self.agent, self.focus, self.request_key = agent, focus, request_key
        # Who the assistant is asking for; recorded on anything it prepares.
        who = (actor or {}).get("email") or (actor or {}).get("name") or ""
        self.requested_by = f"assistant for {who}" if who else "assistant"
        self.allow_actions = allow_actions
        self.project, self.revision = None, None
        self.action_names = set(agent.action_schemas)
        self.schemas_seen: set[str] = set()

    def snapshot(self):
        with self.agent.operation():
            if self.project is None:
                self.project, self.revision = self.agent.engine.project, self.agent.revision
            self.agent.check_scope(self.project, self.revision)
            return self.agent.engine.state()

    def catalogue(self):
        schemas = self.agent.read_schemas
        visible_reads = READS if self.allow_actions else {name: description for name, description in READS.items() if name != "audit"}
        tools = [tool("read_" + name, description, schemas[name]) for name, description in visible_reads.items() if name in schemas]
        name = {"type": "string", "enum": sorted(self.action_names)}
        public_actions = {"type": "string", "enum": sorted(self.action_names - set(SECRET_ACTIONS))}
        tools += [
            tool("get_workspace", "Read active source, service names, retained counters and available capabilities. Use server data, not old chat claims.", object_schema()),
            tool("query_logs", "Search/count actual logs with exact service names. Calls count distinct trace IDs with run-boundary evidence. Model calls count llm.call entries. Visible window matches the UI; retained is bounded to 5000 events. Neither is full provider history; timestamps may lack dates.", LogQuery.model_json_schema()),
            tool("display_filters", "Prepare filters for the page already open. Replaces that page's filters; use empty strings to clear. Does not navigate or change operational data. Returns computed counts for those filters.", DisplayQuery.model_json_schema()),
            tool("build_report", "Build a factual project/run-health report from the existing backend planner, without a nested model call.", object_schema()),
        ]
        if self.allow_actions:
            tools += [
                tool("get_action_schema", "Inspect required parameters before preparing an action. Secret-bearing actions must use open_action_form.", object_schema({"name": name}, ["name"])),
                tool("prepare_action", "Prepare an action for HUMAN REVIEW only. Must inspect its schema first. Nothing executes until the operator approves in the UI. Stop after preparing it; never claim it succeeded.", object_schema({"name": public_actions, "arguments": {"type": "object"}}, ["name", "arguments"])),
                tool("open_action_form", "Offer the existing dashboard form when credentials, a repository or other operator input are needed. Never request credentials in chat.", object_schema({"name": name, "defaults": {"type": "object"}}, ["name", "defaults"])),
            ]
        return tools

    def call(self, name, args):
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be an object")
        if name.startswith("read_") and name[5:] in READS:
            query = name[5:]
            value = self.agent.read(query, args, _project=self.project, _revision=self.revision)
            if query == "incidents" and isinstance(value, list):
                blocks = [{"kind": "incidents", "items": [incident_row(row) for row in value]}]
            elif query == "incident" and isinstance(value, dict) and value.get("id"):
                blocks = [incident_block(value)]
            elif query == "block" and isinstance(value, dict) and value.get("kind"):
                blocks = [value]
            else:
                blocks = [{"kind": "data", "title": query.replace("_", " ").capitalize(), "value": value}]
            scope = f"These results come from the recent data available for {self.project}."
            if query in {"explain", "investigate"}:
                scope += " Suggested causes may still need checking against the evidence."
            if query == "history":
                scope += " Only matching archived incidents are included, rather than a complete timeline."
            return value, blocks, scope
        handlers = {"get_workspace": self.workspace, "query_logs": self.logs, "display_filters": self.display,
                    "build_report": self.report, "get_action_schema": self.action_schema,
                    "prepare_action": self.prepare, "open_action_form": self.form}
        if name not in handlers:
            raise ValueError("Unknown tool; use one of the advertised tools")
        return handlers[name](**args)

    def workspace(self):
        state = self.snapshot()
        with self.agent.operation():
            self.agent.check_scope(self.project, self.revision)
            providers = self.agent.engine.providers().get("providers", [])
        value = {"project": self.project, "attached": state.get("attached", False),
                 "source": {key: (state.get("source") or {}).get(key) for key in ("kind", "name", "service", "label", "healthy", "detail")},
                 "stats": state.get("stats", {}), "services": sorted({row["service"] for row in state.get("events", []) if row.get("service")}),
                 "incident_ids": [row["id"] for row in (state.get("incidents") or [])[-20:]],
                 "run_ids": [row["trace_id"] for row in (state.get("verdicts") or [])[-20:]],
                 "connectors": ([{key: row.get(key) for key in ("name", "kind", "status")} for row in providers]
                                if self.allow_actions else []),
                 "file_sources": list(self.agent.sources) if self.allow_actions else [],
                 "repositories": list(self.agent.repos) if self.allow_actions else [],
                 "actions": sorted(self.action_names) if self.allow_actions else [],
                 "limitations": "Counters describe processed events, not API invocations or complete provider history."}
        # Reuse the existing factual source renderer. Its public fields contain no credentials.
        if self.allow_actions:
            with self.agent.operation():
                self.agent.check_scope(self.project, self.revision)
                source = Planner(self.agent, "What are we watching?", self.focus, allow_model=False).source_status(state)
            blocks = [block for block in source.blocks if block["kind"] not in {"activity", "finding", "followups"}]
        else:
            blocks = []
        return value, blocks, "These are the source details for the workspace you're using."

    def logs(self, **args):
        query = LogQuery.model_validate(args)
        state = self.snapshot()
        events = state.get("events") or []
        if query.window == "retained":
            with self.agent.operation():
                self.agent.check_scope(self.project, self.revision)
                pipeline = self.agent.engine.pipeline
                events = [{"ts": row.ts, "service": row.service, "level": row.level, "text": row.text_redacted}
                          for row in pipeline.hot.recent(5000)] if pipeline else []
        filters = {"service": query.service, "level": query.level, "text": query.text}
        if query.metric == "model_calls":
            filters["text"] = "llm.call"
        rows = matching_logs(events, filters)
        ids, missing = trace_invocations(events, rows, query.service)
        count = (None if missing else len(ids)) if query.metric == "calls" else len(rows)
        label = {"calls": "API calls", "model_calls": "Model calls", "lines": "Matching log entries"}[query.metric]
        scope = f"Based on the latest {len(events)} available log entries from {self.project}, rather than its full history."
        value = {"metric": label, "count": count, "matching_entries": len(rows), "filters": filters,
                 "entries": rows[-query.limit:], "scope": scope}
        if count is None:
            value["limitation"] = "Correlation IDs or run boundaries are missing; do not infer an exact invocation count."
        blocks = [{"kind": "stats", "items": [{"label": label, "value": count if count is not None else "Unavailable"},
                                                 {"label": "Related log entries", "value": len(rows)}]},
                  {"kind": "explanation", "text": scope},
                  {"kind": "evidence", "title": "Supporting logs", "lines": [row.get("text", "") for row in rows[-query.limit:]]}]
        return value, blocks, scope

    def display(self, **args):
        query = DisplayQuery.model_validate(args)
        if query.page != self.focus.get("view"):
            raise ValueError("Only the currently open page can be filtered. Return other data without navigating.")
        defaults = FILTERS[query.page]
        if set(query.filters) - set(defaults) or any(len(value) > 200 for value in query.filters.values()):
            raise ValueError("Use only the advertised page's filter fields, with values up to 200 characters")
        filters = {**defaults, **query.filters}
        if query.page == "/incidents" and (filters["severity"] not in ("", "P1", "P2", "P3", "P4")
                or filters["status"] not in ("", "active", "open", "forming", "resolved")):
            raise ValueError("Invalid incident severity or status")
        if query.page == "/runs" and filters["verdict"] not in ("", "achieved", "hollow", "failed", "incomplete", "degraded", "unknown"):
            raise ValueError("Invalid run outcome")
        state = self.snapshot()
        if query.page == "/logs":
            rows = matching_logs(state.get("events") or [], filters)
        elif query.page == "/incidents":
            rows = [row for row in state.get("incidents") or [] if (not filters["severity"] or row.get("severity") == filters["severity"])
                    and (not filters["status"] or (row.get("status") != "resolved" if filters["status"] == "active" else row.get("status") == filters["status"]))
                    and filters["search"].lower() in incident_search_text(row)]
        else:
            outcomes = {row["trace_id"]: row["outcome"] for row in Workspace(state).runs}
            rows = [row for row in state.get("verdicts") or [] if (not filters["verdict"] or outcomes.get(row["trace_id"]) == filters["verdict"])
                    and filters["search"].lower() in f"{row.get('trace_id')} {row.get('service')} {row.get('reason')}".lower()]
        block = {"kind": "view_update", "path": query.page, "project": self.project,
                 "view_key": self.focus.get("view_key"), "revision": self.focus.get("revision"), "filters": filters}
        return {"page": query.page, "filters": filters, "matching_rows": len(rows)}, [block], "Display-only update to the current page's retained data."

    def report(self):
        state = self.snapshot()
        planner = Planner(self.agent, "Write a report for the team", self.focus, allow_model=False)
        planner.ws = Workspace(state)
        result = planner.report()
        return {"summary": result.narration, "sections": result.blocks[0]["sections"]}, result.blocks, "Current project snapshot, not complete provider history."

    def action_schema(self, name):
        if name not in self.action_names:
            raise ValueError("Unknown action")
        self.schemas_seen.add(name)
        return {"name": name, "schema": self.agent.action_schemas[name], "requires_form": name in SECRET_ACTIONS}, [], "Parameters only; no action has been prepared or executed."

    def prepare(self, name, arguments):
        if name not in self.schemas_seen or name not in self.action_names or name in SECRET_ACTIONS:
            raise ValueError("Inspect the action schema first; credential-bearing actions require the dashboard form")
        if not isinstance(arguments, dict) or any(key in arguments for key in ("secret", "api_key", "token", "password")):
            raise ValueError("Credentials must be entered in the dashboard form, never in chat")
        key = self.request_key + ":" + name + ":" + json.dumps(arguments, sort_keys=True)
        pending = self.agent.prepare(name, arguments, _project=self.project, _revision=self.revision, _request_key=key,
                                     _actor=self.requested_by)
        return Turn("I've prepared the request for your review. Nothing will run until you approve it.",
                    [{"kind": "review", "approval_id": pending["id"], "operation": name,
                      "summary": "Review " + name.replace("_", " ")}], {"pending_approval": pending})

    def form(self, name, defaults):
        if name not in self.action_names or not isinstance(defaults, dict):
            raise ValueError("Choose an advertised action and its public input fields")
        properties = self.agent.action_schemas[name].get("properties", {})
        if any(key not in properties or properties[key].get("writeOnly") for key in defaults):
            raise ValueError("Only public form defaults may be supplied")
        return Turn("Use this form to enter the details. You'll review the request before anything changes.",
                    [{"kind": "solution", "title": "Enter the details", "steps": [{"title": "Open the form",
                       "action": {"operation": name, "args": defaults, "label": "Enter details"}}]}])
