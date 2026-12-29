"""Backend decisions for in-page queries; no model, provider or mutation calls."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from atandra.canvas import plan
from atandra.workspace import page_query


@pytest.fixture
def state():
    events = [{"service": "summarize", "level": "INFO", "text": f"INFO summarize {event} trace_id={trace}", "ts": "12:00:01"}
              for trace in ("trace-a", "trace-b") for event in ("run.started", "llm.call", "run.completed")]
    return {"attached": True, "project": "opik-demo", "events": events + [
        {"service": "process_event", "level": "ERROR", "text": "ERROR process_event run.failed trace_id=trace-c", "ts": "12:00:02"}],
        "stats": {"events": 181}, "verdicts": [], "incidents": [
            {"id": "INC-1", "severity": "P2", "status": "resolved"},
            {"id": "INC-2", "severity": "P2", "status": "open"},
            {"id": "INC-3", "severity": "P3", "status": "forming"}]}


def focus(path="/logs", **filters):
    return {"view": path, "view_key": "page-request-key", "revision": 7, "filters": filters}


@pytest.mark.parametrize("question", ["how many times summarise api called", "How many times was the summarize API called?",
    "Count API invocations for summarize", "how often is summarize called?"])
def test_service_count_beats_summary_and_counts_distinct_traces(state, question):
    engine = SimpleNamespace(pipeline=object(), state=lambda: state)
    operations = SimpleNamespace(engine=engine, operation=nullcontext)
    turn = plan(operations, question, focus())
    assert turn.narration == "summarize was called 2 times in the recent logs."
    stats = next(block for block in turn.blocks if block["kind"] == "stats")
    assert [item["value"] for item in stats["items"]] == [2, 6]
    context = next(block for block in turn.blocks if block["kind"] == "explanation")
    assert "latest 7 log entries" in context["text"] and "rather than its full history" in context["text"]
    assert "trace ID" in context["technical"]["text"]
    assert "181" not in turn.narration  # ingestion totals are not invocation counts
    assert "no run verdicts" not in turn.narration
    assert not any(block["kind"] == "view_update" for block in turn.blocks)
    assert turn.presentation["target"] == "chat"


def test_plain_workspace_summary_keeps_its_existing_route(state):
    assert page_query("Summarize the workspace", state, focus()) is None
    assert page_query("Show failed runs", state, {}) is None


def test_service_name_alone_cannot_trigger_a_workspace_summary(state):
    engine = SimpleNamespace(pipeline=object(), state=lambda: state)
    runtime = SimpleNamespace(answer_query=lambda question: {"answer": "Service-specific evidence", "evidence": []})
    turn = plan(SimpleNamespace(engine=engine, operation=nullcontext, runtime=runtime), "What happened to the summarize API?", focus())
    assert turn.narration == "Service-specific evidence"


def test_llm_call_count_is_not_a_trace_count(state):
    state["events"].append({"service": "summarize", "level": "INFO", "text": "INFO summarize llm.call trace_id=trace-a"})
    lead, blocks = page_query("How many LLM calls for summarize?", state, focus())
    assert "3 model calls" in lead
    assert not any(block["kind"] == "view_update" for block in blocks)
    _, display = page_query("Show LLM calls for summarize", state, focus())
    assert display[0]["filters"]["text"] == "llm.call"


def test_trace_id_without_a_service_run_boundary_is_not_a_reliable_invocation(state):
    state["events"] = [{"service": "summarize", "level": "INFO", "text": "INFO summarize llm.call trace_id=trace-c"},
                       {"service": "process_event", "level": "INFO", "text": "INFO process_event run.started trace_id=trace-c"}]
    lead, blocks = page_query("How many times summarize called?", state, focus())
    assert "isn't enough information to reliably count" in lead


def test_log_filters_include_the_operator_current_filters(state):
    lead, blocks = page_query("Show summarize logs", state, focus(text="llm.call", level="INFO"))
    assert "2 log entries" in lead
    assert blocks[0]["filters"] == {"text": "llm.call", "level": "INFO", "service": "summarize"}
    _, cleared = page_query("clear filters", state, focus(text="llm.call", level="INFO", service="summarize"))
    assert cleared[0]["filters"] == {"text": "", "level": "", "service": ""}


def test_missing_correlation_never_becomes_a_fabricated_call_count(state):
    state["events"][0]["text"] = "INFO summarize run.started"
    lead, blocks = page_query("How many times summarize api called?", state, focus())
    assert "isn't enough information to reliably count" in lead
    assert next(b for b in blocks if b["kind"] == "stats")["items"][0]["value"] == "Unavailable"


def test_unknown_and_ambiguous_services_do_not_change_filters(state):
    lead, blocks = page_query("How many times unknown_api called?", state, focus())
    assert "cannot match unknown_api" in lead and blocks == []
    state["events"] += [{"service": "project-a.summarize", "level": "INFO", "text": "INFO project-a.summarize run.started trace_id=a"},
                        {"service": "project-b.summarize", "level": "INFO", "text": "INFO project-b.summarize run.started trace_id=b"}]
    state["events"] = [row for row in state["events"] if row["service"] != "summarize"]
    lead, blocks = page_query("How many times summarise api called?", state, focus())
    assert "several services" in lead and blocks == []


def test_empty_window_is_not_presented_as_a_provider_wide_zero(state):
    state["events"] = []
    lead, blocks = page_query("How many API calls?", state, focus())
    assert "0 API calls" in lead
    context = next(b for b in blocks if b["kind"] == "explanation")["text"]
    assert "never been called" in context and "latest 0 log entries" in context


def test_p2_filters_change_the_incident_page_with_correct_count(state):
    lead, blocks = page_query("Show me P2 incidents", state, focus("/incidents"))
    assert "2 P2 incidents" in lead
    assert blocks[0]["filters"] == {"search": "", "status": "", "severity": "P2"}
    lead, blocks = page_query("Only unresolved P2 incidents", state, focus("/incidents"))
    assert "1 P2 unresolved incident" in lead
    assert blocks[0]["filters"]["status"] == "active"


def test_explicit_subject_beats_current_page_without_forcing_navigation(state):
    lead, blocks = page_query("Show failed runs", state, focus("/logs"))
    assert "available run results" in lead
    assert all(block["kind"] != "view_update" for block in blocks)
    lead, blocks = page_query("How many times summarize API called?", state, focus("/overview"))
    assert "was called 2 times" in lead
    assert all(block["kind"] != "view_update" for block in blocks)
    assert any(block["kind"] == "evidence" and all(isinstance(line, str) for line in block["lines"]) for block in blocks)


def test_run_filter_counts_derived_outcomes_the_same_as_the_page(state):
    state["verdicts"] = [{"trace_id": "a", "verdict": "unknown"}, {"trace_id": "b", "verdict": "failed"}]
    lead, blocks = page_query("Show hollow runs", state, focus("/runs"), {"a": "hollow", "b": "failed"})
    assert "1 run that completed with a missing step" in lead and blocks[0]["filters"]["verdict"] == "hollow"


@pytest.mark.parametrize("question", ["resolve P2 incidents", "close all incidents", "delete logs", "suppress errors", "apply fix"])
def test_display_queries_cannot_perform_operational_mutations(state, question):
    assert page_query(question, state, focus("/incidents")) is None
