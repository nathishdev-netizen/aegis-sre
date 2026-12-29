"""Source chat and connector ingestion share backend state; no network or model calls."""

import asyncio
from contextlib import nullcontext
import json
import threading
import time
from types import SimpleNamespace

import pytest

from atandra.agent_actions import LocalOperations
from atandra.canvas import plan
from atandra.contracts.events import RawRecord
from atandra.l1_ingestion.providers import ProviderRegistry
from atandra.server import AtandraApp


class Provider:
    last_error = ""

    def __init__(self, rows):
        self.rows = rows

    def query_logs(self, query):
        return [row for row in self.rows if not query.service or row.service == query.service]

    def list_services(self):
        return [{"name": "chatbot"}]


@pytest.fixture
def agent(tmp_path, monkeypatch):
    from app.core import llm
    monkeypatch.setattr(llm, "is_available", lambda: False)
    engine = AtandraApp()
    engine._stop.set()
    engine._thread.join(timeout=2)
    engine.registry = ProviderRegistry(tmp_path / "providers.json")
    engine.registry.add({"name": "paideia", "kind": "opik", "api_key": "private-provider-key"})
    rows = [RawRecord("opik", "2026-12-11 10:00:01 INFO chatbot lookup.finished trace_id=trace-1 access_token=secret-value",
                      service="chatbot", collected_at="2026-12-11T10:00:01Z")]
    provider = Provider(rows)
    monkeypatch.setattr(engine.registry, "build", lambda name: provider)
    operations = LocalOperations(engine, {}, {}, tmp_path / "integration")
    yield operations, provider
    operations.close()
    engine.close()


@pytest.mark.parametrize("question", ["What are being watched?", "What is being watched?",
    "What are we watching?", "Which services are being monitored?", "List connected sources",
    "Show connectors", "Is Opik connected?"])
def test_source_questions_use_backend_metadata_without_log_search(agent, question, monkeypatch):
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    monkeypatch.setattr(operations.runtime, "answer_query", lambda *_: pytest.fail("Metadata used log search"))
    turn = plan(operations, question)
    assert "paideia" in turn.narration and "chatbot" in turn.narration
    facts = next(block for block in turn.blocks if block.get("title") == "What we're watching")["value"]
    assert facts["Log entries read"] == 1
    assert facts["Services"] == "chatbot" and facts["Status"] == "Connected"
    assert "private-provider-key" not in json.dumps(turn.blocks)
    assert operations.engine.router.budget.calls_made == 0


def test_registered_connector_is_available_but_not_claimed_to_be_watched(agent):
    operations, _ = agent
    turn = plan(operations, "What is being watched?")
    assert "Nothing is being watched" in turn.narration
    assert "Configured connectors: paideia" in turn.narration
    assert operations.engine.pipeline is None
    assert "private-provider-key" not in json.dumps(turn.blocks)


def test_initial_connector_batch_reaches_chat_once_and_is_redacted(agent):
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    first = operations.runtime.snapshot()["log_lines"]
    assert len(first) == 1
    assert "secret-value" not in json.dumps(first)
    operations.engine.pull_provider()
    assert len(operations.runtime.snapshot()["log_lines"]) == 1
    reply = plan(operations, "What happened in lookup?")
    assert "lookup" in reply.narration
    assert any(block.get("evidence") for block in reply.blocks)


def test_switch_and_stop_clear_previous_connector_evidence(agent):
    operations, provider = agent
    operations.provider_stream("paideia", "chatbot")
    provider.rows = []
    operations.provider_stream("paideia", "another-service")
    assert operations.runtime.snapshot()["log_lines"] == []
    assert "No recent log lines" in plan(operations, "What happened in lookup?").narration
    operations.provider_stream("")
    assert operations.engine.pipeline is None
    assert "Nothing is being watched" in plan(operations, "What is being watched?").narration


def test_failed_connection_switch_preserves_the_current_source(agent, monkeypatch):
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    monkeypatch.setattr(operations.engine.registry, "check", lambda name: {"ok": False, "detail": "unreachable"})
    assert not operations.provider_stream("unreachable")["ok"]
    assert operations.engine.provider_source == "paideia"
    assert len(operations.runtime.snapshot()["log_lines"]) == 1


def test_connector_health_uses_polling_not_the_placeholder_file(agent, monkeypatch):
    operations, provider = agent
    engine = operations.engine
    operations.provider_stream("paideia", "chatbot")
    monkeypatch.setattr(engine, "_thread", SimpleNamespace(is_alive=lambda: True))
    assert engine.health()["status"] == "ok"
    provider.rows = []
    provider.last_error = "Opik rejected the API key"
    engine.pull_provider()
    assert engine.health()["status"] == "degraded"
    assert not engine._source_descriptor()["healthy"]
    turn = plan(operations, "What is being watched?")
    assert "Opik rejected" in next(block for block in turn.blocks if block["kind"] == "explanation")["text"]
    assert next(block for block in turn.blocks if block["kind"] == "data")["value"]["Status"] == "Needs attention"
    provider.last_error = ""
    engine.pull_provider()
    assert engine.health()["status"] == "ok"  # A successful empty poll is healthy.
    engine._provider_poll_at = time.time() - engine.STALE_AFTER_S - 1
    assert engine.health()["status"] == "degraded"


def test_late_poll_cannot_feed_records_into_a_different_source(agent, monkeypatch):
    operations, provider = agent
    engine = operations.engine
    operations.provider_stream("paideia", "chatbot")
    started, release = threading.Event(), threading.Event()

    def delayed(query):
        started.set()
        assert release.wait(3)
        return [RawRecord("opik", "INFO chatbot stale.record", service="chatbot")]

    monkeypatch.setattr(provider, "query_logs", delayed)
    results = []
    worker = threading.Thread(target=lambda: results.append(engine.pull_provider()))
    worker.start()
    try:
        assert started.wait(3)
        operations.provider_stream("")
    finally:
        release.set()
        worker.join(timeout=3)
    assert results[0]["detail"] == "source changed during connector poll"
    assert operations.runtime.snapshot()["log_lines"] == []


def test_partial_connector_failure_is_not_hidden_by_a_later_success(agent, monkeypatch):
    operations, provider = agent

    def query(query):
        provider.last_error = "one service is unreachable" if query.service == "chatbot" else ""
        return []

    monkeypatch.setattr(provider, "query_logs", query)
    monkeypatch.setattr(provider, "list_services", lambda: [{"name": "chatbot"}, {"name": "jobs"}])
    operations.provider_stream("paideia")
    assert "one service is unreachable" in operations.engine._provider_problem()


def test_legacy_runtime_feed_is_preserved_when_no_scoped_runtime_is_injected(agent, monkeypatch):
    operations, _ = agent
    from atandra import server
    fed = []
    monkeypatch.setattr(server, "_v1_runtime", lambda: SimpleNamespace(
        ingest_line=lambda line, source: fed.append(line)))
    operations.engine.runtime = None
    operations.provider_stream("paideia", "chatbot")
    assert len(fed) == 1
    assert operations.runtime.snapshot()["log_lines"] == []


def test_overview_does_not_turn_zero_verdicts_into_success():
    state = {"attached": True, "project": "paideia", "stats": {"events": 299}, "verdicts": []}
    agent = SimpleNamespace(engine=SimpleNamespace(pipeline=object(), state=lambda: state), operation=nullcontext)
    turn = plan(agent, "overview")
    assert "299 log entries" in turn.narration and "Run results aren't available" in turn.narration
    assert "All 0" not in turn.narration
    assert next(block for block in turn.blocks if block["kind"] == "finding")["tone"] != "good"


def test_report_distinguishes_ingested_logs_from_missing_run_results():
    state = {"attached": True, "project": "paideia", "stats": {"events": 181}, "verdicts": []}
    agent = SimpleNamespace(engine=SimpleNamespace(pipeline=object(), state=lambda: state), operation=nullcontext)
    turn = plan(agent, "Write a report for the team", allow_model=False)
    summary = next(block for block in turn.blocks if block["kind"] == "report")["sections"][0]["body"]
    assert "181 log entries" in summary and "Run results aren't available" in summary
    assert "0 runs read" not in summary


def test_source_word_does_not_override_an_incident_question():
    from atandra.canvas import Planner
    assert not Planner(None, "Show failed runs from the connected source", {}).source_question()
    assert not Planner(None, "Why is the watched service failing?", {}).source_question()


def test_suggested_demo_questions_are_read_only_and_work_without_a_model(agent):
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    snapshot = operations.state()
    prompts = [item["prompt"] for item in snapshot["suggestions"]["default"]]
    assert prompts[:3] == ["What are we watching?", "overview", "incidents"]
    assert "Write a report for the team" in prompts
    assert not any("investigate" in prompt for prompt in prompts)
    for prompt in prompts:
        assert plan(operations, prompt).blocks
    assert operations.engine.router.budget.calls_made == 0
    assert operations.recent_approvals() == []


def test_opik_uuid_run_ids_are_recognized_from_home_without_page_focus():
    identifier = "01a26506-d36a-7048-b3a8-e85154c9a03b"
    state = {"project": "paideia", "verdicts": [{"trace_id": identifier, "verdict": "unknown", "steps": []}]}
    operations = SimpleNamespace(engine=SimpleNamespace(pipeline=object(), state=lambda: state), operation=nullcontext)
    turn = plan(operations, f"run {identifier}")
    assert any(block["kind"] == "run" and block["trace_id"] == identifier for block in turn.blocks)


@pytest.mark.parametrize("quick", [None, {"headline": "Old source headline"}])
def test_late_model_headline_cannot_overwrite_a_new_source(agent, monkeypatch, quick):
    from app.core import llm
    operations, provider = agent
    operations.provider_stream("paideia", "chatbot")
    started, release = threading.Event(), threading.Event()
    detailed = []

    def headline(snapshot):
        started.set()
        assert release.wait(3)
        return quick

    monkeypatch.setattr(llm, "is_available", lambda: True)
    monkeypatch.setattr(llm, "interpret_headline", headline)
    monkeypatch.setattr(llm, "interpret_run", lambda snapshot: detailed.append(snapshot))
    operations.runtime.dev_mode = True
    operations.runtime._request_interpretation()
    try:
        assert started.wait(3)
        provider.rows = []
        operations.provider_stream("paideia", "another-service")
    finally:
        release.set()
    deadline = time.monotonic() + 3
    while operations.runtime._interpreting and time.monotonic() < deadline:
        time.sleep(.01)
    assert not operations.runtime._interpreting
    assert operations.runtime.snapshot()["summary"] != "Old source headline"
    assert not detailed


def test_agui_stream_contains_the_source_answer_and_render_blocks(agent, monkeypatch, tmp_path):
    from ag_ui.core import RunAgentInput
    from atandra.agui import create_app
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    monkeypatch.setenv("ATANDRA_OPERATOR_TOKEN", "a" * 40)
    monkeypatch.setenv("ATANDRA_GATEWAY_TOKEN", "b" * 40)
    monkeypatch.setenv("ATANDRA_AGENT_SOURCES", "{}")
    monkeypatch.setenv("ATANDRA_AGENT_REPOS", "{}")
    monkeypatch.setenv("ATANDRA_AGENT_STATE_DIR", str(tmp_path))
    app = create_app()
    endpoint = next(route.endpoint for route in app.routes if route.path == "/internal/ag-ui/atandra")
    request = SimpleNamespace(headers={"authorization": "Bearer " + "b" * 40},
                              app=SimpleNamespace(state=SimpleNamespace(agent=operations)))
    response = endpoint(request, RunAgentInput(thread_id="test-thread", run_id="test-run", state={},
                        messages=[{"id": "q1", "role": "user", "content": "What is being watched?"}],
                        tools=[], context=[], forwarded_props={}))

    async def collect():
        return "".join([chunk async for chunk in response.body_iterator])

    stream = asyncio.run(collect())
    assert "paideia" in stream and "show_data" in stream and "RUN_FINISHED" in stream
    assert "private-provider-key" not in stream


def test_conversation_retries_reuse_the_same_pending_review(agent):
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    params = {"name": "paideia", "service": "chatbot"}
    guard = {"_project": operations.engine.project, "_revision": operations.revision, "_request_key": "thread:run:watch"}
    first = operations.prepare("provider_stream", params, **guard)
    second = operations.prepare("provider_stream", params, **guard)
    assert first["id"] == second["id"]
    assert len(operations.recent_approvals()) == 1
    assert operations.review(first["id"])["status"] == "pending"
    assert operations.engine.provider_source == "paideia"


def test_conversation_rejects_stale_source_reads_and_preparations(agent):
    from fastapi import HTTPException
    operations, _ = agent
    operations.provider_stream("paideia", "chatbot")
    with pytest.raises(HTTPException) as read_error:
        operations.read("incidents", {}, _project="different-project", _revision=operations.revision)
    assert read_error.value.status_code == 409
    with pytest.raises(HTTPException) as write_error:
        operations.prepare("provider_stream", {"name": "paideia", "service": "chatbot"},
                           _project=operations.engine.project, _revision=operations.revision + 1)
    assert write_error.value.status_code == 409
    assert operations.recent_approvals() == []


def test_conversation_catalogue_keeps_secrets_and_approval_decisions_out_of_tools(agent):
    from atandra.conversation_tools import Tools
    operations, _ = agent
    tools = Tools(operations, {}, "thread:run").catalogue()
    names = {item["function"]["name"] for item in tools}
    assert {"read_incidents", "read_investigate", "read_run", "query_logs", "prepare_action", "open_action_form"} <= names
    assert not names & {"approve", "decide", "execute", "apply_fix"}
    prepare = next(item for item in tools if item["function"]["name"] == "prepare_action")
    choices = prepare["function"]["parameters"]["properties"]["name"]["enum"]
    assert "apply_fix" in choices and "provider_stream" in choices
    assert "connector_add" not in choices and "repo_add" not in choices
    assert "private-provider-key" not in json.dumps(tools)
