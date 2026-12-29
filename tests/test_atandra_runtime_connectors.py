"""Connectors added from the dashboard, per project, with their own credentials.

No network: Opik answers through a stand-in transport, and no MCP server is
started. The shapes below are the ones a live Opik Cloud workspace returned.
"""

from __future__ import annotations

import io
import json
import stat
import sys
import tempfile
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from atandra.l1_ingestion import opik  # noqa: E402
from atandra.l1_ingestion import providers as providers_module  # noqa: E402
from atandra.l1_ingestion.opik import OpikProvider, parse_service_names  # noqa: E402
from atandra.l1_ingestion.providers import LogFilter, ProviderRegistry  # noqa: E402


def iso(minutes_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


def chatbot_trace(tid: str, minutes_ago: float, finished: bool = True) -> dict:
    trace = {"id": tid, "name": "LangGraph", "start_time": iso(minutes_ago), "duration": 9168.0,
             "thread_id": "conv:CONV-1", "environment": "prod", "total_estimated_cost": 0.000541}
    if finished:
        trace["end_time"] = iso(minutes_ago - 0.1)
    return trace


def chatbot_spans(tid: str, minutes_ago: float) -> list[dict]:
    at = lambda offset: iso(minutes_ago - offset)  # noqa: E731
    return [
        {"id": "s0", "trace_id": tid, "name": "LangGraph", "parent_span_id": None,
         "type": "general", "start_time": at(0)},
        {"id": "s1", "trace_id": tid, "name": "check_in_scope", "parent_span_id": "s0",
         "type": "general", "start_time": at(0.01), "duration": 1898.0,
         "metadata": {"langgraph_step": 2}},
        {"id": "s2", "trace_id": tid, "name": "RunnableSequence", "parent_span_id": "s1",
         "type": "general", "start_time": at(0.011), "duration": 1890.0},
        {"id": "s3", "trace_id": tid, "name": "ChatOpenAI", "parent_span_id": "s2", "type": "llm",
         "start_time": at(0.012), "duration": 1886.0, "model": "gpt-4o-mini",
         "metadata": {"provider": "openai"}, "usage": {"total_tokens": 3500}},
        {"id": "s4", "trace_id": tid, "name": "out_of_scope", "parent_span_id": "s0",
         "type": "general", "start_time": at(0.05), "duration": 2.0,
         "metadata": {"langgraph_step": 3}},
    ]


class FakeOpik:
    def __init__(self, traces, spans, failures=()):
        self.traces, self.spans = traces, spans
        self.failures = list(failures)
        self.requests: list[str] = []

    def __call__(self, request):
        self.requests.append(request.full_url)
        if self.failures:
            code = self.failures.pop(0)
            raise urllib.error.HTTPError(request.full_url, code, "fail", {}, io.BytesIO())
        if "/traces?" in request.full_url:
            return {"content": self.traces if "page=1" in request.full_url else []}
        return {"content": self.spans if "page=1" in request.full_url else []}


@pytest.fixture(autouse=True)
def fresh_cache():
    opik._cache.clear()
    yield
    opik._cache.clear()


def provider(fake, **kwargs) -> OpikProvider:
    return OpikProvider("paideia-chatbot", workspace="team", api_key="k", fetch=fake,
                        sleep=lambda _: None, **kwargs)


def test_a_trace_becomes_one_run_of_lines_joined_on_trace_id():
    fake = FakeOpik([chatbot_trace("t1", 10)], chatbot_spans("t1", 10))
    records = provider(fake, service_names={"LangGraph": "chatbot"}).query_logs(LogFilter(since_minutes=60))
    lines = [r.payload for r in records]
    assert [line.split()[4] for line in lines] == [
        "run.started", "check_in_scope", "llm.call", "out_of_scope", "run.completed"]
    assert all("trace_id=t1" in line and " chatbot " in line for line in lines)
    assert "model=gpt-4o-mini" in lines[2] and "tokens=3500" in lines[2] and "in 1886ms" in lines[2]
    assert "status=ok" in lines[-1] and "tokens=3500" in lines[-1]
    assert {r.service for r in records} == {"chatbot"} and {r.host for r in records} == {"prod"}
    # LangChain plumbing that succeeded says nothing about the flow.
    assert not any("RunnableSequence" in line for line in lines)


def test_a_failure_carries_the_cause_from_the_traceback():
    trace = chatbot_trace("t1", 10)
    spans = chatbot_spans("t1", 10)
    spans[2]["error_info"] = {"exception_type": "Exception", "traceback":
        "AuthenticationError(\"Error code: 401 - key expired\")Traceback (most recent call last): ..."}
    lines = [r.payload for r in provider(FakeOpik([trace], spans)).query_logs(LogFilter())]
    failed = [line for line in lines if " ERROR " in line]
    # A failing plumbing span is kept: it is where the error surfaced.
    assert any("RunnableSequence" in line for line in failed)
    assert "run.failed" in lines[-1] and "key expired" in lines[-1]


def test_a_trace_still_running_waits_for_the_next_poll():
    fake = FakeOpik([chatbot_trace("t1", 10, finished=False)], chatbot_spans("t1", 10))
    assert provider(fake).query_logs(LogFilter()) == []


def test_the_line_budget_keeps_whole_runs_and_returns_them_oldest_first():
    traces = [chatbot_trace("old", 30), chatbot_trace("new", 5)]
    spans = chatbot_spans("old", 30) + chatbot_spans("new", 5)
    records = provider(FakeOpik(traces, spans)).query_logs(LogFilter(limit=6))
    assert {r.payload.split("trace_id=")[1].split()[0] for r in records} == {"new"}
    both = provider(FakeOpik(traces, spans)).query_logs(LogFilter(limit=100))
    assert "trace_id=old" in both[0].payload and "trace_id=new" in both[-1].payload


def test_spans_come_from_one_listing_not_one_request_per_trace():
    traces = [chatbot_trace(f"t{i}", 10 + i) for i in range(30)]
    spans = [s for i in range(30) for s in chatbot_spans(f"t{i}", 10 + i)]
    fake = FakeOpik(traces, spans)
    provider(fake).query_logs(LogFilter())
    assert len(fake.requests) == 2


def test_rate_limiting_is_waited_out_and_a_bad_key_is_reported():
    fake = FakeOpik([chatbot_trace("t1", 10)], chatbot_spans("t1", 10), failures=[429])
    assert provider(fake).query_logs(LogFilter())
    opik._cache.clear()
    rejected = provider(FakeOpik([], [], failures=[401]))
    assert rejected.query_logs(LogFilter()) == []
    assert rejected.last_error == "Opik rejected the API key"


def test_services_are_trace_names_unless_renamed_and_state_their_environment():
    traces = [chatbot_trace("t1", 10), {**chatbot_trace("t2", 12), "name": "process_event"}]
    listed = provider(FakeOpik(traces, []), service_names=parse_service_names(
        "LangGraph=chatbot, bad, =x")).list_services()
    assert {entry["name"] for entry in listed} == {"chatbot", "process_event"}
    assert all(entry["env"] == "prod" for entry in listed)


# -- the connector store -------------------------------------------------------

def registry() -> ProviderRegistry:
    return ProviderRegistry(Path(tempfile.mkdtemp()) / "providers.json")


def test_opik_connectors_never_list_their_key():
    store = registry()
    assert store.add({"name": "all", "kind": "opik"})["ok"]          # every project
    assert not store.add({"name": "bad", "kind": "opik", "base_url": "ftp://x"})["ok"]
    assert store.add({"name": "p", "kind": "opik", "project": "paideia-chatbot",
                      "workspace": "team", "api_key": "sk-secret"})["ok"]
    listed = next(row for row in store.list() if row["name"] == "p")
    assert listed["has_key"] and "sk-secret" not in json.dumps(listed)
    assert "team/paideia-chatbot" in listed["target"]
    assert isinstance(store.build("p"), OpikProvider)
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_each_mcp_connector_starts_with_its_own_credentials(monkeypatch):
    started = {}

    class Client:
        def __init__(self, command, env=None):
            started[tuple(command)] = env

    monkeypatch.setattr(providers_module, "McpClient", Client)
    store = registry()
    for name, key in (("one", "key-1"), ("two", "key-2")):
        assert store.add({"name": name, "kind": "mcp", "command": ["vendor-mcp", name],
                          "logs_tool": "search", "env": {"VENDOR_KEY": key},
                          "secret_env": "VENDOR_KEY"})["ok"]
        store.build(name)
    assert started == {("vendor-mcp", "one"): {"VENDOR_KEY": "key-1"},
                       ("vendor-mcp", "two"): {"VENDOR_KEY": "key-2"}}
    assert all(row["has_key"] and "key-" not in json.dumps(row) for row in store.list())


# -- the dashboard action ------------------------------------------------------

@pytest.fixture
def operations(monkeypatch, tmp_path):
    from atandra.agent_actions import LocalOperations
    from atandra.server import AtandraApp
    engine = AtandraApp()
    engine._stop.set()
    engine.registry = ProviderRegistry(tmp_path / "providers.json")
    ops = LocalOperations(engine, {}, {}, tmp_path / "state")
    yield ops
    ops.close()
    engine.close()


def settle(ops, key):
    for _ in range(100):
        record = ops.review(key)
        if record["status"] not in {"pending", "executing"}:
            return record
        time.sleep(0.02)
    raise AssertionError("the action did not finish")


OPIK_FORM = {"name": "paideia", "kind": "opik", "workspace": "team",
             "project": "paideia-chatbot", "service_names": "LangGraph=chatbot",
             "secret": "sk-live-123"}


def test_the_secret_is_never_stored_with_the_review_or_shown(operations):
    pending = operations.prepare("connector_add", dict(OPIK_FORM))
    assert pending["review"]["credential"] == "provided"
    assert "sk-live-123" not in json.dumps(pending)
    with operations.database() as db:
        assert "sk-live-123" not in json.dumps([dict(r) for r in db.execute("SELECT * FROM approvals")])
    assert "secret" in operations.action_schemas["connector_add"]["properties"]
    assert operations.action_schemas["connector_add"]["properties"]["secret"]["format"] == "password"


def test_approving_registers_the_connector_with_its_key(operations):
    pending = operations.prepare("connector_add", dict(OPIK_FORM))
    operations.decide(pending["id"], "approve")
    assert settle(operations, pending["id"])["status"] == "succeeded"
    entry = operations.engine.registry._load()[0]
    assert entry["api_key"] == "sk-live-123" and entry["service_names"] == {"LangGraph": "chatbot"}
    assert operations.secrets == {}
    assert "sk-live-123" not in json.dumps(operations.state())


def test_rejecting_forgets_the_secret(operations):
    pending = operations.prepare("connector_add", dict(OPIK_FORM))
    operations.decide(pending["id"], "reject")
    assert operations.secrets == {} and operations.engine.registry._load() == []


def test_the_review_shows_exactly_what_an_mcp_connector_will_run(operations):
    pending = operations.prepare("connector_add", {
        "name": "vendor", "kind": "mcp", "command": "uvx some-mcp --flag",
        "logs_tool": "search_logs", "secret_env": "VENDOR_KEY", "secret": "abc"})
    assert pending["review"]["runs"] == ["uvx", "some-mcp", "--flag"]
    assert "installed" in pending["review"]


@pytest.mark.parametrize("form, message", [
    ({"name": "Bad Name", "kind": "opik", "project": "p"}, "lowercase"),
    ({"name": "x", "kind": "signoz"}, "SigNoz URL"),
    ({"name": "x", "kind": "mcp", "logs_tool": "t"}, "command"),
    ({"name": "x", "kind": "mcp", "command": "srv", "logs_tool": "t", "secret": "s"}, "environment variable"),
    ({"name": "x", "kind": "opik", "project": "p", "url": "ftp://x"}, "http"),
])
def test_incomplete_forms_are_refused_before_review(operations, form, message):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as refused:
        operations.prepare("connector_add", form)
    assert message in str(refused.value.detail)
    assert operations.secrets == {}


def test_the_chat_cannot_add_connectors():
    from atandra.canvas import AGENT_ACTIONS
    assert "connector_add" not in AGENT_ACTIONS


# -- MCP: the transport and the Opik MCP preset --------------------------------

FAKE_SERVER = r'''
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "tools/call":
        # Real servers log before answering; opik-mcp sends this first.
        print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message",
                          "params": {"level": "info", "data": "working"}}), flush=True)
        if msg["params"]["name"] == "broken":
            result = {"content": [{"type": "text", "text": "project not found"}], "isError": True}
        else:
            result = {"content": [{"type": "text", "text": "ok " + json.dumps(msg["params"]["arguments"], sort_keys=True)}]}
    else:
        result = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "fake"}}
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
'''


def test_the_mcp_client_reads_past_notifications_to_its_answer():
    from atandra.l1_ingestion.providers import McpClient
    client = McpClient([sys.executable, "-c", FAKE_SERVER], timeout_s=20)
    try:
        assert client.call_tool("list", {"a": 1}) == 'ok {"a": 1}'
        with pytest.raises(RuntimeError, match="project not found"):
            client.call_tool("broken", {})
    finally:
        client.close()


SPAN_TABLE = """[list: span | 900 tok]
Found 3 spans (page 1, showing 3 of 3):

id | trace_id | name | type | start_time | duration_ms | model | usage | error_info
s1 | t1 | check_in_scope | general | 2026-12-09T06:48:06Z | 1898 |  |  | 
s2 | t1 | ChatOpenAI | llm | 2026-12-09T06:48:07Z | 513 | gpt-4o-mini | {"total_tokens": 3500} | 
s3 | t2 | ChatOpenAI | llm | 2026-12-09T06:50:07Z | 290 |  |  | {"exception_type":"Exception","traceback":"AuthenticationError(\\"Error code: 401 - key expired\\")Traceback (most recent call last):\\n  File x"}

Use page=2 for next 3 results.
"""


def test_a_span_table_joins_on_trace_id_and_keeps_model_tokens_and_cause():
    from atandra.l1_ingestion.tabular import to_log_lines
    lines = to_log_lines(SPAN_TABLE)
    assert len(lines) == 3
    assert "trace_id=t1" in lines[0] and "trace_id=t1" in lines[1] and "trace_id=t2" in lines[2]
    assert "model=gpt-4o-mini" in lines[1] and "tokens=3500" in lines[1] and "type=llm" in lines[1]
    assert " ERROR " in lines[2] and "key expired" in lines[2] and "Traceback" not in lines[2]


def test_a_preset_is_not_overwritten_by_blank_form_fields():
    store = registry()
    assert store.add({"name": "o", "kind": "mcp", "preset": "opik-mcp", "logs_tool": "",
                      "command": None, "arguments": {"entity_type": "span", "project_name": "p"}})["ok"]
    entry = store._load()[0]
    assert entry["logs_tool"] == "list" and entry["command"] == ["uvx", "opik-mcp"]
    assert entry["since_argument"] == "since" and entry["arguments"]["project_name"] == "p"


def test_the_opik_mcp_form_puts_workspace_project_and_key_where_the_server_reads_them(operations):
    pending = operations.prepare("connector_add", {
        "name": "paideia-mcp", "kind": "mcp", "preset": "opik-mcp",
        "workspace": "team", "project": "paideia-chatbot", "secret": "sk-mcp"})
    assert pending["review"]["runs"] == ["uvx", "opik-mcp"]
    assert "sk-mcp" not in json.dumps(pending)
    operations.decide(pending["id"], "approve")
    assert settle(operations, pending["id"])["status"] == "succeeded"
    entry = operations.engine.registry._load()[0]
    assert entry["env"] == {"OPIK_WORKSPACE": "team", "OPIK_API_KEY": "sk-mcp"}
    assert entry["arguments"]["project_name"] == "paideia-chatbot"
    assert entry["arguments"]["entity_type"] == "span" and entry["logs_tool"] == "list"


def test_a_blank_project_reads_every_project_with_separate_services():
    class Source:
        key = ("fake",)

        def projects(self):
            return [{"name": "shop", "last_updated_trace_at": iso(1)},
                    {"name": "bot", "last_updated_trace_at": iso(2)},
                    {"name": "dormant", "last_updated_trace_at": iso(60 * 24 * 30)}]

        def traces(self, project, since):
            self.asked = getattr(self, "asked", []) + [project]
            return [chatbot_trace(f"{project}-t", 10)]

        def spans(self, project, since):
            return chatbot_spans(f"{project}-t", 10)

    source = Source()
    every = OpikProvider("", service_names={"LangGraph": "chatbot"}, source=source)
    records = every.query_logs(LogFilter(since_minutes=60))
    assert {r.service for r in records} == {"shop.chatbot", "bot.chatbot"}
    assert "dormant" not in source.asked          # no request for a project with no traces
    assert {s["name"] for s in every.list_services()} == {"shop.chatbot", "bot.chatbot"}
    one = OpikProvider("shop", source=Source())
    assert {r.service for r in one.query_logs(LogFilter(since_minutes=60))} == {"langgraph"}


class TableClient:
    """Answers like opik-mcp: pipe tables, newest first, prose around them."""

    def __init__(self):
        self.calls = []

    def call_tool(self, name, args):
        self.calls.append(args)
        if args["entity_type"] == "project":
            return ("[list: project]\nFound 1 projects:\n\nid | name | last_updated_trace_at\n"
                    f"p1 | paideia-chatbot | {iso(1)}\n\nprojected: 3 of 8 fields")
        if args["entity_type"] == "trace":
            return ("[list: trace]\n\nid | name | start_time | end_time | duration_ms | error_info | "
                    "total_estimated_cost | thread_id | environment\n"
                    f"t1 | LangGraph | {iso(10)} | {iso(9.9)} | 9168 |  | 0.000541 | conv:CONV-1 | prod\n\n"
                    "Use page=2 for next results.")
        return ("[list: span]\n\nid | trace_id | name | type | start_time | duration_ms | model | provider | "
                "usage | error_info | parent_span_id | metadata\n"
                f"s3 | t1 | ChatOpenAI | llm | {iso(9.99)} | 1886 | gpt-4o-mini | openai | "
                '{"total_tokens": 3500} |  | s2 | {"langgraph_step": 2}\n'
                f"s1 | t1 | check_in_scope | general | {iso(9.995)} | 1898 |  |  |  |  | s0 | "
                '{"langgraph_step": 2}\n'
                f"s0 | t1 | LangGraph | general | {iso(10)} | 9168 |  |  |  |  |  | \n\n"
                "Open a row in Opik: https://example")

    def close(self):
        pass


def test_the_mcp_route_gives_the_same_runs_steps_and_services():
    from atandra.l1_ingestion.opik import McpSource
    client = TableClient()
    provider = OpikProvider("", service_names={"LangGraph": "chatbot"},
                            source=McpSource(client, ("t",)))
    lines = [r.payload for r in provider.query_logs(LogFilter(since_minutes=60))]
    assert [line.split()[4] for line in lines] == ["run.started", "check_in_scope", "llm.call", "run.completed"]
    assert "paideia-chatbot.chatbot" in lines[0] and "thread=conv:CONV-1" in lines[0]
    assert "tokens=3500" in lines[2] and "step=2" in lines[2] and "cost=0.000541" in lines[-1]
    assert provider.client is client
    assert all(call.get("since", "").endswith("m") for call in client.calls if call["entity_type"] != "project")


def test_the_opik_mcp_preset_builds_the_opik_adapter(monkeypatch):
    class Client:
        def __init__(self, command, env=None):
            self.env = env

    monkeypatch.setattr(providers_module, "McpClient", Client)
    store = registry()
    store.add({"name": "o", "kind": "mcp", "preset": "opik-mcp",
               "env": {"OPIK_API_KEY": "k", "OPIK_WORKSPACE": "team"}, "secret_env": "OPIK_API_KEY"})
    built = store.build("o")
    assert isinstance(built, OpikProvider) and built.project == ""


def test_mcp_steps_in_the_same_second_keep_the_order_they_ran_in():
    from atandra.l1_ingestion.opik import McpSource
    second = iso(9.99)[:19] + "Z"
    client = TableClient()
    original = client.call_tool

    def same_second(name, args):
        text = original(name, args)
        if args["entity_type"] != "span":
            return text
        # Both steps stamped in one second, listed newest first as the server does.
        return text.replace(iso(9.99), second).replace(iso(9.995), second)

    client.call_tool = same_second
    lines = [r.payload for r in OpikProvider("", source=McpSource(client, ("o",))).query_logs(
        LogFilter(since_minutes=60))]
    assert [line.split()[4] for line in lines][1:3] == ["check_in_scope", "llm.call"]


def test_a_connector_can_watch_every_service_one_or_a_chosen_few():
    from atandra.server import AtandraApp
    asked: list[str] = []

    class Provider:
        def query_logs(self, query):
            asked.append(query.service)
            return []

    class Registry:
        def check(self, name):
            return {"ok": True}

        def build(self, name):
            return Provider()

        def services(self, name):
            return {"ok": True, "services": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}

    engine = AtandraApp()
    engine._stop.set()
    engine.registry = Registry()
    try:
        assert engine.stream_provider("conn", "")["project"] == "conn"
        assert asked == ["a", "b", "c"]
        asked.clear()
        assert engine.stream_provider("conn", "c")["project"] == "conn:c"
        assert asked == ["c"]
        asked.clear()
        # A chosen few: order and repeats do not make a different project.
        assert engine.stream_provider("conn", " b, a ,a")["project"] == "conn:a+b"
        assert asked == ["a", "b"]
        assert engine._source_descriptor()["label"] == "streaming a, b via conn"
    finally:
        engine.stream_provider("")
        engine.close()
        # Each choice made a project store; leave none behind in ~/.atandra.
        import shutil
        from atandra.l3_storage.store import ATANDRA_HOME
        for folder in ("conn", "conn-c", "conn-a-b"):
            shutil.rmtree(ATANDRA_HOME / "projects" / folder, ignore_errors=True)
