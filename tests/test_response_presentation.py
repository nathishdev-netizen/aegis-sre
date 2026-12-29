"""Presentation is a validated backend choice; it cannot change facts or execute actions."""

import json
from types import SimpleNamespace

import pytest

from atandra.canvas import Turn
from atandra.presentation import SCHEMA, choose_presentation


def operations(router=None):
    return SimpleNamespace(engine=SimpleNamespace(router=router))


@pytest.mark.parametrize("blocks", [
    [{"kind": "data", "value": {"Source": "paideia", "Services": "all services"}}],
    [{"kind": "stats", "items": [{"label": "API calls", "value": 2}]}],
    [{"kind": "answer", "text": "The connection is healthy."}],
])
def test_short_factual_answers_default_to_chat(blocks):
    result = choose_presentation(operations(), "What are we watching?", {"view": "/logs"}, Turn("I'm watching paideia.", blocks))
    assert result["target"] == "chat" and result["decision_source"] == "fallback"
    assert result["expandable"]


@pytest.mark.parametrize("kind", ["report", "compare", "runs", "incident"])
def test_detailed_results_use_the_workspace(kind):
    assert choose_presentation(operations(), "Show the result", {}, Turn("Done", [{"kind": kind}]))["target"] == "workspace"


def test_explicit_detail_request_and_large_table_use_the_workspace():
    small = Turn("I'm watching paideia.", [{"kind": "data", "value": {"Source": "paideia"}}])
    assert choose_presentation(operations(), "Show details on the main page", {}, small)["target"] == "workspace"
    large = Turn("Found records", [{"kind": "data", "value": [{"id": n} for n in range(8)]}])
    assert choose_presentation(operations(), "What did you find?", {}, large)["target"] == "workspace"


def test_filter_updates_use_the_existing_page_without_a_full_report():
    router = SimpleNamespace(available=lambda task: pytest.fail("Clear display actions need no model call"))
    turn = Turn("I found 2 P2 incidents.", [{"kind": "view_update", "path": "/incidents", "filters": {"severity": "P2"}}])
    result = choose_presentation(operations(router), "Show P2 incidents", {}, turn)
    assert result["target"] == "workspace" and result["layout"] == "compact"
    assert result["chat_summary"] == "I've updated the incident list."
    assert result["decision_source"] == "policy"


def test_approval_stays_available_and_no_model_may_approve_it():
    pending = {"id": "approval", "status": "pending"}
    turn = Turn("Review this action.", [{"kind": "review", "approval_id": "approval"}], {"pending_approval": pending})
    result = choose_presentation(operations(), "Watch a source", {}, turn)
    assert result["target"] == "chat"
    assert turn.state["pending_approval"] is pending and pending["status"] == "pending"


def test_model_selects_surface_from_metadata_without_rewriting_facts():
    calls = []
    def chat(*args, **kwargs):
        calls.append((args, kwargs))
        return '{"target":"workspace"}'
    router = SimpleNamespace(available=lambda task: task == "present_response", chat=chat)
    turn = Turn("There were 2 calls.", [{"kind": "stats", "items": [{"label": "API calls", "value": 2}]},
                                       {"kind": "data", "value": {"private_detail": "not sent to presentation model"}}])
    result = choose_presentation(operations(router), "Explain this on the page", {"view": "/logs"}, turn)
    assert result["target"] == "workspace" and result["decision_source"] == "model"
    assert turn.narration == "There were 2 calls." and turn.blocks[0]["items"][0]["value"] == 2
    args, kwargs = calls[0]
    assert args[0] == "present_response" and kwargs["response_schema"] == SCHEMA
    assert "not sent to presentation model" not in json.dumps(args)


@pytest.mark.parametrize("response", [None, "invalid JSON", '{"target":"execute"}', '{"target":"workspace","operation":"apply_fix"}'])
def test_invalid_model_output_keeps_the_backend_fallback(response):
    router = SimpleNamespace(available=lambda task: True, chat=lambda *args, **kwargs: response)
    result = choose_presentation(operations(router), "What are we watching?", {}, Turn("paideia", [{"kind": "data", "value": {"Source": "paideia"}}]))
    assert result["target"] == "chat" and result["decision_source"] == "fallback"


def test_provider_failure_cannot_hide_a_valid_answer():
    def failed(*args, **kwargs):
        raise TimeoutError("provider timed out")
    router = SimpleNamespace(available=lambda task: True, chat=failed)
    turn = Turn("I'm watching paideia.", [{"kind": "data", "value": {"Source": "paideia"}}])
    assert choose_presentation(operations(router), "What are we watching?", {}, turn)["target"] == "chat"
    assert turn.narration == "I'm watching paideia."


def test_governed_model_request_uses_a_strict_schema_and_bounded_output(tmp_path, monkeypatch):
    from atandra.l7_reasoning.governance import AuditLog, Budget
    from atandra.l7_reasoning.router import ModelRouter
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("ATANDRA_MODEL_PRESENT_RESPONSE", "groq:openai/gpt-oss-120b")
    requests = []
    def transport(url, headers, body, timeout):
        requests.append(body)
        return {"choices": [{"message": {"content": '{"target":"chat"}'}}]}
    router = ModelRouter(Budget(1, 0), AuditLog(tmp_path / "audit.jsonl"), transport=transport)
    result = choose_presentation(operations(router), "How many calls?", {}, Turn("2 calls.", [{"kind": "stats", "items": []}]))
    assert result["decision_source"] == "model" and router.budget.calls_made == 1
    assert requests[0]["response_format"]["json_schema"]["strict"] is True
    assert requests[0]["max_completion_tokens"] == 1024
    assert "present_response" in (tmp_path / "audit.jsonl").read_text()
