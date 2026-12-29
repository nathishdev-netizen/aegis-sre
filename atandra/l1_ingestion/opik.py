"""Opik connector: an Opik project's traces as Atandra log lines.

Opik (Comet Cloud or self-hosted) records each LLM/agent run as a trace made of
spans. Atandra reads log lines, so each finished trace becomes one run joined on
trace_id, one line per meaningful span:

    2026-12-07 12:29:34.184 INFO  chatbot  run.started trace_id=01a2... thread=conv:CONV-829 trace=langgraph
    2026-12-07 12:29:35.497 INFO  chatbot  check_in_scope trace_id=01a2... step=2 in 1898ms
    2026-12-07 12:29:35.503 INFO  chatbot  llm.call trace_id=01a2... model=gpt-4o-mini tokens=3500 in 1886ms
    2026-12-07 12:29:43.351 INFO  chatbot  run.completed trace_id=01a2... spans=9 llm_calls=1 status=ok in 9168ms

Read-only against Opik, over its REST API, so no MCP server or extra runtime is
needed. Credentials belong to the connector, not the process environment, so
several projects in different workspaces can be connected side by side.

Trace inputs and outputs are never copied into lines: they hold what end users
typed, and every line can reach a model.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from atandra.contracts.events import RawRecord

CLOUD_URL = "https://www.comet.com/opik/api"
# LangChain plumbing: one span per call, nothing about the flow. Kept when it fails.
PLUMBING = re.compile(r"^(Runnable\w*|\w*PromptTemplate|\w*OutputParser)$")
PAGE = 500
MAX_SPAN_PAGES = 20
MAX_TRACE_PAGES = 10
# The engine rebuilds a provider for every poll and asks once per service, so
# one fetch is shared for a short while instead of repeated per question.
CACHE_SECONDS = 15.0

_cache: dict[tuple, tuple[float, datetime, list[dict], dict[str, list[dict]]]] = {}
_cache_lock = threading.Lock()


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def stamp(value: str) -> str:
    return parse_time(value).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def slug(name: str) -> str:
    # Underscores stay: "process_event" is also the function's name in the
    # code, and turning it into "process-event" made it unmatchable.
    return re.sub(r"[^a-z0-9_]+", "-", str(name).lower()).strip("-") or "opik"


def clean(text: Any, limit: int = 200) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip().replace('"', "'")
    return text[:limit] + ("…" if len(text) > limit else "")


def error_text(err: dict) -> str:
    """Opik often leaves `message` empty and puts the cause on the first line
    of `traceback`, e.g. AuthenticationError("Error code: 401 - ...")."""
    text = err.get("message") or (err.get("traceback") or "").split("Traceback")[0]
    return clean(text or err.get("exception_type") or "unknown error")


# A Python frame line, and the vendor trees whose frames are someone else's code.
_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
_VENDOR = re.compile(r"/(?:site-packages|dist-packages|venv|\.venv|lib/python[\d.]+)/")
MAX_FRAMES = 3


def traceback_frames(err: dict) -> list[str]:
    """The failing span's own code frames, as indented traceback lines.

    error_text keeps only the message ("name 'x' is not defined"), which names
    no file. Opik also stores the full traceback, and its project frames are
    the one place a trace says WHICH file and line raised. Emitted as
    continuation lines under the span's error line, they fold into the same
    event - exactly how a logged Python traceback arrives - so detection keeps
    them as evidence and the code mapper can reach the line that failed."""
    frames = [f'  File "{m.group(1)}", line {m.group(2)}, in {m.group(3)}'
              for m in _FRAME.finditer(str(err.get("traceback") or ""))
              if not _VENDOR.search(m.group(1))]
    # The deepest frames are nearest the raise.
    return frames[-MAX_FRAMES:]


def parse_service_names(text: str) -> dict[str, str]:
    """"LangGraph=chatbot, process_event=agent-connect" -> a mapping."""
    pairs = (part.split("=", 1) for part in str(text or "").split(",") if "=" in part)
    return {key.strip(): value.strip() for key, value in pairs if key.strip() and value.strip()}


def trace_lines(trace: dict, spans: list[dict], service: str) -> list[tuple[str, str]]:
    """(collected_at, line) pairs for one finished trace, in time order."""
    tid = trace["id"]
    thread = trace.get("thread_id") or (trace.get("metadata") or {}).get("thread_id")
    head = f"trace_id={tid}" + (f" thread={thread}" if thread else "")

    def line(when: str, level: str, event: str, fields: str = "") -> tuple[str, str]:
        return when, f"{stamp(when)} {level:<5} {service}  {event} {head}{fields}"

    out = [line(trace["start_time"], "INFO", "run.started", f" trace={slug(trace['name'])}")]
    llm_calls = tokens = 0
    failed = bool(trace.get("error_info"))
    first_error = ""
    for span in sorted(spans, key=lambda s: s["start_time"]):
        if span.get("parent_span_id") is None and span.get("name") == trace["name"]:
            continue  # the root span repeats the trace itself
        kind = span.get("type") or "general"
        if kind != "llm" and not span.get("error_info") and PLUMBING.match(span.get("name", "")):
            continue
        meta = span.get("metadata") or {}
        fields = ""
        if meta.get("langgraph_step") is not None:
            fields += f" step={meta['langgraph_step']}"
        event = span.get("name") or "span"
        if kind == "llm":
            llm_calls += 1
            event = "llm.call"
            if span.get("model"):
                fields += f" model={span['model']}"
            if span.get("provider") or meta.get("provider"):
                fields += f" provider={span.get('provider') or meta.get('provider')}"
            used = (span.get("usage") or {}).get("total_tokens")
            if used:
                tokens += int(used)
                fields += f" tokens={used}"
        elif kind == "tool":
            fields += " type=tool"
        level = "INFO"
        if span.get("error_info"):
            failed, level = True, "ERROR"
            first_error = first_error or error_text(span["error_info"])
            fields += f' error="{error_text(span["error_info"])}"'
        if span.get("duration") is not None:
            fields += f" in {round(span['duration'])}ms"
        out.append(line(span["start_time"], level, event, fields))
        if span.get("error_info"):
            out.extend((span["start_time"], frame) for frame in traceback_frames(span["error_info"]))

    summary = f" spans={len(spans)} llm_calls={llm_calls}"
    if tokens:
        summary += f" tokens={tokens}"
    if trace.get("total_estimated_cost"):
        summary += f" cost={float(trace['total_estimated_cost']):.6f}"
    if failed:
        message = error_text(trace["error_info"]) if trace.get("error_info") else first_error
        summary += f' status=error error="{message or "a step failed"}"'
    else:
        summary += " status=ok"
    if trace.get("duration") is not None:
        summary += f" in {round(trace['duration'])}ms"
    out.append(line(trace.get("end_time") or trace["start_time"], "ERROR" if failed else "INFO",
                    "run.failed" if failed else "run.completed", summary))
    return out


def _urlopen(request: urllib.request.Request) -> dict:
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


# -- where the data comes from -------------------------------------------------
#
# Two sources, one shape. Each returns Opik's own records as dicts with the
# REST API's field names, so everything after this point - which projects are
# active, how a trace becomes lines, what a service is - is written once.

class HttpSource:
    """Opik's REST API, called directly."""

    def __init__(self, workspace: str = "", api_key: str = "", base_url: str = "",
                 fetch: Callable[[urllib.request.Request], dict] = _urlopen,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.base = (base_url or CLOUD_URL).rstrip("/") + "/v1/private"
        self.headers = {"Accept": "application/json"}
        if api_key:
            self.headers["authorization"] = api_key
        if workspace:
            self.headers["Comet-Workspace"] = workspace
        self.key = ("http", self.base, workspace, api_key)
        self._fetch = fetch
        self._sleep = sleep

    def _get(self, path: str, **params) -> dict:
        request = urllib.request.Request(
            f"{self.base}/{path}?{urllib.parse.urlencode(params)}", headers=self.headers)
        for attempt in range(3):
            try:
                return self._fetch(request)
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 2:
                    raise
                # Rate limited. Wait as told, briefly: the engine loop is waiting too.
                wait = (exc.headers or {}).get("Retry-After", "")
                self._sleep(min(float(wait), 10.0) if wait.isdigit() else 2.0 * (attempt + 1))
        raise RuntimeError("unreachable")

    def projects(self) -> list[dict]:
        return self._get("projects", page=1, size=100).get("content", [])

    def traces(self, project: str, since: datetime) -> list[dict]:
        found: list[dict] = []
        for page in range(1, MAX_TRACE_PAGES + 1):
            batch = self._get("traces", project_name=project, page=page, size=100,
                              truncate="true").get("content", [])
            found.extend(t for t in batch if parse_time(t["start_time"]) >= since)
            if len(batch) < 100 or parse_time(batch[-1]["start_time"]) < since:
                break
        return found

    def spans(self, project: str, since: datetime) -> list[dict]:
        # One paged listing for the whole project, not a request per trace:
        # a free Comet workspace rate-limits per-trace reads within seconds.
        found: list[dict] = []
        for page in range(1, MAX_SPAN_PAGES + 1):
            batch = self._get("spans", project_name=project, page=page, size=PAGE,
                              truncate="true").get("content", [])
            found.extend(batch)
            if len(batch) < PAGE or parse_time(batch[-1]["start_time"]) < since:
                break
        return found


def parse_table(text: str) -> list[dict]:
    """Rows of an opik-mcp `list` reply ("id | name | start_time | ...") as dicts.

    Cells holding JSON (usage, error_info, metadata) are decoded, empty cells
    are None, and duration_ms is renamed to the API's `duration`, so a row
    reads like the REST record it came from.
    """
    rows: list[dict] = []
    headers: list[str] | None = None
    for raw in str(text).splitlines():
        if " | " not in raw and not raw.rstrip().endswith("|"):
            if headers is not None and rows and not raw.strip():
                break              # the table ended; prose follows
            continue
        cells = [cell.strip() for cell in raw.split(" | ")]
        if headers is None:
            if "id" in cells:
                headers = cells
            continue
        if len(cells) != len(headers):
            continue               # a cell held " | " itself; never guess columns
        row: dict[str, Any] = {}
        for name, value in zip(headers, cells):
            if value == "":
                row[name] = None
            elif value[0] in "{[":
                try:
                    row[name] = json.loads(value)
                except ValueError:
                    row[name] = value
            else:
                row[name] = value
        if "duration_ms" in row:
            value = row.pop("duration_ms")
            row["duration"] = float(value) if value not in (None, "") else None
        for name in ("total_estimated_cost",):
            if row.get(name) is not None:
                try:
                    row[name] = float(row[name])
                except (TypeError, ValueError):
                    row[name] = None
        rows.append(row)
    return rows


TRACE_FIELDS = ["id", "name", "start_time", "end_time", "duration", "error_info",
                "total_estimated_cost", "thread_id", "environment"]
SPAN_FIELDS = ["id", "trace_id", "name", "type", "start_time", "duration", "model",
               "provider", "usage", "error_info", "parent_span_id", "metadata"]


class McpSource:
    """The same records through Comet's own MCP server (`uvx opik-mcp`)."""

    def __init__(self, client, key: tuple = ()) -> None:
        self.client = client
        self.key = ("mcp",) + tuple(key)

    def _list(self, entity: str, since: datetime | None = None, **arguments) -> list[dict]:
        found: list[dict] = []
        for page in range(1, MAX_TRACE_PAGES + 1):
            args = {"entity_type": entity, "page": page, "size": 100, **arguments}
            if since is not None:
                minutes = int((datetime.now(timezone.utc) - since).total_seconds() // 60) + 1
                args["since"] = f"{max(1, minutes)}m"
            batch = parse_table(self.client.call_tool("list", args))
            found.extend(batch)
            if len(batch) < 100:
                break
        return found

    def projects(self) -> list[dict]:
        return self._list("project", fields=["id", "name", "last_updated_trace_at"])

    def traces(self, project: str, since: datetime) -> list[dict]:
        return [t for t in self._list("trace", since, project_name=project, fields=TRACE_FIELDS)
                if t.get("start_time") and parse_time(t["start_time"]) >= since]

    def spans(self, project: str, since: datetime) -> list[dict]:
        # The table's times are whole seconds, so several steps of one run
        # share a stamp. Rows arrive newest first in their true order, so
        # reversed, a stable sort on time keeps the order they ran in.
        return self._list("span", since, project_name=project, fields=SPAN_FIELDS)[::-1]


# -- the connector ---------------------------------------------------------------

class OpikProvider:
    """Reads an Opik workspace. Implements the TelemetryProvider protocol.

    `project` names one project; empty means every project in the workspace,
    and then each service is "<project>.<run type>" so they never mix.
    """

    def __init__(self, project: str = "", workspace: str = "", api_key: str = "",
                 base_url: str = "", service_names: dict[str, str] | None = None,
                 provider_name: str = "opik",
                 fetch: Callable[[urllib.request.Request], dict] = _urlopen,
                 sleep: Callable[[float], None] = time.sleep, source=None) -> None:
        self.name = provider_name
        self.project = project
        self.source = source or HttpSource(workspace, api_key, base_url, fetch, sleep)
        # The engine closes `provider.client` after each poll; an MCP source has one.
        self.client = getattr(self.source, "client", None)
        self.service_names = service_names or {}
        self.last_error = ""

    def capabilities(self) -> set[str]:
        return {"logs"}

    def _projects(self, since: datetime) -> list[str]:
        if self.project:
            return [self.project]
        names = []
        for row in self.source.projects():
            last = row.get("last_updated_trace_at")
            # Only projects that traced in the window cost a request.
            if row.get("name") and (not last or parse_time(last) >= since):
                names.append(row["name"])
        return names

    def _download(self, since: datetime, with_spans: bool) -> tuple[list[dict], dict[str, list[dict]]]:
        traces: list[dict] = []
        spans: dict[str, list[dict]] = {}
        for project in self._projects(since):
            found = self.source.traces(project, since)
            for trace in found:
                trace["_project"] = project
            traces.extend(found)
            if found and with_spans:
                # A span can be stamped a moment before its trace, so widen a little.
                floor = min(parse_time(t["start_time"]) for t in found) - timedelta(seconds=5)
                for span in self.source.spans(project, floor):
                    spans.setdefault(span.get("trace_id") or "", []).append(span)
        return traces, spans

    def _traces_since(self, since: datetime, with_spans: bool = True,
                      ttl: float = CACHE_SECONDS) -> tuple[list[dict], dict[str, list[dict]]]:
        key = (self.source.key, self.project or "*", with_spans)
        with _cache_lock:
            hit = _cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl and hit[1] <= since:
                return [t for t in hit[2] if parse_time(t["start_time"]) >= since], hit[3]
        traces, spans = self._download(since, with_spans)
        with _cache_lock:
            _cache[key] = (time.monotonic(), since, traces, spans)
        return traces, spans

    def _failed(self, exc: Exception) -> None:
        if isinstance(exc, urllib.error.HTTPError):
            self.last_error = {
                401: "Opik rejected the API key",
                403: "The API key cannot read this workspace",
                # Opik Cloud answers 404, not 401, to a key it does not know.
                404: "Opik found no such workspace or project, or the API key cannot see it",
                429: "Opik is rate limiting this workspace; it will be retried",
            }.get(exc.code, f"Opik answered HTTP {exc.code}")
        elif isinstance(exc, RuntimeError):
            self.last_error = f"Opik MCP server: {clean(exc, 300)}"
        else:
            self.last_error = f"Could not reach Opik: {exc.__class__.__name__}"

    # -- the provider interface ------------------------------------------------

    def service_of(self, trace: dict) -> str:
        name = trace.get("name") or ""
        service = self.service_names.get(name) or slug(name)
        return service if self.project else f"{trace.get('_project', 'opik')}.{service}"

    def query_logs(self, query) -> list[RawRecord]:
        """Finished traces in the window, newest first until `limit` lines, then
        returned oldest first. A trace still running is left for the next poll."""
        since = datetime.now(timezone.utc) - timedelta(minutes=max(1, query.since_minutes))
        try:
            traces, spans = self._traces_since(since)
            self.last_error = ""
        except (urllib.error.URLError, OSError, ValueError, KeyError, RuntimeError) as exc:
            self._failed(exc)
            return []

        chosen: list[list[tuple[str, str, str, str]]] = []
        total = 0
        for trace in sorted(traces, key=lambda t: t["start_time"], reverse=True):
            if not trace.get("end_time"):
                continue
            service = self.service_of(trace)
            if query.service and service != query.service:
                continue
            lines = [(when, text, service, trace.get("environment") or "")
                     for when, text in trace_lines(trace, spans.get(trace["id"], []), service)]
            if chosen and total + len(lines) > query.limit:
                break
            chosen.append(lines)
            total += len(lines)
        return [RawRecord(source_id=f"{self.name}:opik", payload=text, service=service,
                          host=env, collected_at=when)
                for group in reversed(chosen) for when, text, service, env in group]

    def list_services(self, days: int = 7) -> list[dict[str, Any]] | None:
        # A week, not a day: a quiet service (a chatbot used twice a week) is
        # exactly the one a short window drops from the list.
        since = datetime.now(timezone.utc) - timedelta(days=days)
        try:
            # Asked on every poll of an all-services watch: trace names only,
            # no spans, and kept for minutes rather than seconds.
            traces, _ = self._traces_since(since, with_spans=False, ttl=300.0)
        except (urllib.error.URLError, OSError, ValueError, KeyError, RuntimeError) as exc:
            self._failed(exc)
            return None
        counts: dict[str, int] = {}
        envs: dict[str, str] = {}
        for trace in traces:
            service = self.service_of(trace)
            counts[service] = counts.get(service, 0) + 1
            envs.setdefault(service, trace.get("environment") or "")
        # "env" is stated, even when empty, so the registry does not sample a
        # day of spans on every poll just to label environments.
        return [{"name": name, "records": count, "env": envs[name]}
                for name, count in sorted(counts.items(), key=lambda item: -item[1])]
