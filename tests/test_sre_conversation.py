"""Real coordinator/tool flow with scripted provider replies; never external inference."""

import copy
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from atandra.canvas import Turn
from atandra.conversation import Conversation, history


def call(name, args=None, key="call-1"):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": key, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args or {})}}]}


def finish(answer="There were 2 calls.", evidence=None, results=None, **kwargs):
    return call("finish", {"answer": answer, "evidence_ids": evidence or ["E1"],
                          "result_ids": results if results is not None else ["E1"], **kwargs})


class Router:
    def __init__(self, replies, available=True):
        self.replies = iter(replies)
        self.enabled = available
        self.requests = []

    def available(self, task):
        assert task == "conversation"
        return self.enabled

    def complete(self, task, messages, **kwargs):
        self.requests.append((copy.deepcopy(messages), kwargs))
        return next(self.replies)


@pytest.fixture
def ops():
    source = {"kind": "connector", "name": "paideia", "label": "streaming paideia", "healthy": True, "service": ""}
    events = [{"ts": "12:00:01", "service": "summarize", "level": "INFO", "text": f"INFO summarize {event} trace_id={trace}"}
              for trace in ("a", "b") for event in ("run.started", "llm.call", "run.completed")]
    state = {"attached": True, "project": "paideia", "source": source, "events": events, "stats": {"events": 181},
             "incidents": [{"id": "INC-1", "severity": "P2", "status": "resolved", "evidence": ["INFO summarize run.completed"]},
                           {"id": "INC-2", "severity": "P2", "status": "open", "evidence": ["ERROR api request.failed timeout"]}], "verdicts": []}
    engine = SimpleNamespace(project="paideia", state=lambda: copy.deepcopy(state), pipeline=object(),
                             providers=lambda: {"providers": [{"name": "paideia", "kind": "opik", "status": "ok", "api_key": "never-share-this"}]})
    operations = SimpleNamespace(engine=engine, revision=3, operation=nullcontext, sources={"shipyard": "registered-file"}, repos={},
        prepared=[], read_calls=[], read_schemas={"incidents": {"type": "object", "properties": {}},
        "incident": {"type": "object", "properties": {"incident_id": {"type": "string"}}, "required": ["incident_id"]},
        "investigate": {"type": "object", "properties": {"incident_id": {"type": "string"}}}},
        action_schemas={"provider_stream": {"type": "object", "properties": {"name": {"type": "string"}, "service": {"type": "string"}}},
                        "connector_add": {"type": "object", "properties": {"name": {"type": "string"}, "kind": {"type": "string"}, "secret": {"type": "string", "writeOnly": True}}}})
    def scope(project, revision):
        if project != engine.project or revision != operations.revision:
            raise HTTPException(409, "Source changed")
    operations.check_scope = scope
    def read(name, args, **guard):
        scope(guard["_project"], guard["_revision"])
        operations.read_calls.append((name, args))
        if name == "incidents":
            return copy.deepcopy(state["incidents"])
        if name == "incident":
            return copy.deepcopy(next(row for row in state["incidents"] if row["id"] == args["incident_id"]))
        if name == "investigate":
            return {"verified": True, "statement": "The request timed out.", "evidence_refs": ["ERROR api request.failed timeout"]}
        raise ValueError("Unknown read")
    operations.read = read
    def prepare(name, args, **guard):
        scope(guard["_project"], guard["_revision"])
        operations.prepared.append((name, args, guard))
        return {"id": "a" * 32, "status": "pending"}
    operations.prepare = prepare
    operations.runtime = SimpleNamespace(answer_query=lambda question, **kwargs: {"answer": "Observed keyword matches.", "evidence": [], "source": "patterns"})
    return operations


def run(ops, replies, prompt="How many times summarize API called?", focus=None, messages=None, available=True):
    ops.conversation_router = Router(replies, available)
    focus = focus or {"view": "/logs", "view_key": "view-1", "revision": 8, "filters": {}}
    output = list(Conversation(ops, prompt, focus, messages or [{"role": "user", "content": prompt}], "thread:run").run())
    assert isinstance(output[-1], Turn)
    return output[-1], output


def test_model_queries_computed_count_then_returns_grounded_chat_answer(ops):
    turn, progress = run(ops, [call("query_logs", {"service": "summarize", "metric": "calls"}), finish()])
    assert turn.narration == "There were 2 calls."
    assert turn.state["conversation"]["mode"] == "model"
    assert turn.presentation["target"] == "chat"
    assert next(b for b in turn.blocks if b["kind"] == "stats")["items"][0]["value"] == 2
    assert any(isinstance(item, dict) and item.get("activity") == "Checking the logs" for item in progress)
    messages = ops.conversation_router.requests[1][0]
    observation = json.loads(messages[-1]["content"])
    assert observation["value"]["count"] == 2 and observation["value"]["matching_entries"] == 6
    assert "never-share-this" not in json.dumps(ops.conversation_router.requests)


def test_followup_receives_previous_conversation_and_displayed_incident_ids(ops):
    previous = [{"role": "user", "content": "List incidents"}, {"role": "assistant", "content": "Two incidents were found.",
                "tool_calls": [{"function": {"name": "show_incidents", "arguments": '{"items":[{"id":"INC-1"},{"id":"INC-2"}]}'}}]},
                {"role": "user", "content": "Explain the second one"}]
    turn, _ = run(ops, [call("read_incident", {"incident_id": "INC-2"}),
                       finish("INC-2 records a timed-out API request.", target="workspace")],
                  prompt="Explain the second one", messages=previous)
    assert ops.read_calls == [("incident", {"incident_id": "INC-2"})]
    sent = ops.conversation_router.requests[0][0]
    assert "INC-2" in sent[2]["content"] and "List incidents" in sent[1]["content"]
    assert turn.presentation["target"] == "workspace" and any(b["kind"] == "incident" for b in turn.blocks)


def test_model_reuses_existing_investigation_agent(ops):
    turn, _ = run(ops, [call("read_investigate", {"incident_id": "INC-2"}),
                       finish("The recorded investigation found a timeout.", target="workspace")], prompt="Investigate INC-2")
    assert ops.read_calls == [("investigate", {"incident_id": "INC-2"})]
    assert turn.state["conversation"]["mode"] == "model"


def test_typed_page_update_keeps_origin_and_is_not_invented_by_model(ops):
    turn, _ = run(ops, [call("display_filters", {"page": "/incidents", "filters": {"severity": "P2", "status": "active"}}),
                       finish("One unresolved P2 incident is shown.", target="chat")],
                  focus={"view": "/incidents", "view_key": "original-view", "revision": 14}, prompt="Only unresolved P2 incidents")
    block = next(b for b in turn.blocks if b["kind"] == "view_update")
    assert block["filters"] == {"search": "", "status": "active", "severity": "P2"}
    assert block["revision"] == 14 and block["view_key"] == "original-view"
    assert turn.presentation["target"] == "workspace" and turn.presentation["layout"] == "compact"


def test_successful_display_tool_cannot_be_lost_when_model_omits_result_card(ops):
    turn, _ = run(ops, [call("display_filters", {"page": "/incidents", "filters": {"severity": "P2"}}),
                       finish("Showing **P2** incidents.", evidence=["E0"], results=[])],
                  focus={"view": "/incidents", "view_key": "original-view", "revision": 14}, prompt="Show P2 incidents")
    assert turn.narration == "Showing P2 incidents."
    assert next(b for b in turn.blocks if b["kind"] == "view_update")["filters"]["severity"] == "P2"
    assert "E1" in turn.state["conversation"]["evidence_ids"]
    assert turn.presentation["target"] == "workspace" and turn.presentation["layout"] == "compact"


def test_action_prepares_once_and_stops_for_review_without_executing(ops):
    turn, _ = run(ops, [call("get_action_schema", {"name": "provider_stream"}),
                       call("prepare_action", {"name": "provider_stream", "arguments": {"name": "paideia", "service": "summarize"}})],
                  prompt="Watch summarize in paideia")
    assert len(ops.prepared) == 1 and len(ops.conversation_router.requests) == 2
    assert turn.state["pending_approval"]["status"] == "pending"
    assert "Nothing will run until you approve" in turn.narration
    assert ops.prepared[0][2]["_request_key"].startswith("thread:run:")
    assert turn.state["conversation"]["awaiting_review"]


def test_sensitive_input_uses_existing_form_and_never_creates_an_action(ops):
    turn, _ = run(ops, [call("open_action_form", {"name": "connector_add", "defaults": {"name": "new", "kind": "opik"}})], prompt="Connect another Opik workspace")
    assert ops.prepared == []
    assert turn.blocks[-1]["steps"][0]["action"]["operation"] == "connector_add"
    assert turn.presentation["target"] == "chat"
    assert not turn.presentation["expandable"]


@pytest.mark.parametrize("tool_name,args", [
    ("approve_action", {"id": "x"}), ("execute", {"command": "rm -rf /"}),
    ("prepare_action", {"name": "provider_stream", "arguments": {"name": "paideia"}}),
    ("open_action_form", {"name": "connector_add", "defaults": {"secret": "not-allowed"}}),
    ("display_filters", {"page": "/incidents", "filters": {"severity": "P2"}}),
])
def test_invalid_or_unauthorized_tools_are_rejected_and_model_can_recover(ops, tool_name, args):
    turn, _ = run(ops, [call(tool_name, args), finish("Which connection would you like to use?", evidence=["E0"], results=[], kind="clarification")])
    assert ops.prepared == [] and turn.presentation["target"] == "chat"
    observation = json.loads(ops.conversation_router.requests[1][0][-1]["content"])
    assert "error" in observation


def test_fabricated_evidence_is_rejected_before_repair(ops):
    turn, _ = run(ops, [finish("Invented cause.", evidence=["E99"], results=[]),
                       finish("I'm watching paideia.", evidence=["E0"], results=["E0"])])
    assert "Invented" not in turn.narration
    assert "Cite only evidence IDs" in ops.conversation_router.requests[1][0][-1]["content"]


def test_source_switch_during_model_call_cannot_prepare_an_action(ops):
    ops.conversation_router = Router([call("get_action_schema", {"name": "provider_stream"}),
                                     call("prepare_action", {"name": "provider_stream", "arguments": {"name": "paideia"}})])
    original = ops.conversation_router.complete
    def complete(*args, **kwargs):
        value = original(*args, **kwargs)
        if len(ops.conversation_router.requests) == 2:
            ops.engine.project = "different-project"
        return value
    ops.conversation_router.complete = complete
    with pytest.raises(HTTPException, match="Source changed"):
        list(Conversation(ops, "Watch paideia", {}, [], "thread:run").run())
    assert ops.prepared == []


def test_repeated_read_reuses_evidence_without_repeating_investigation(ops):
    turn, _ = run(ops, [call("read_investigate", {"incident_id": "INC-2"}),
                       call("read_investigate", {"incident_id": "INC-2"}), finish("The incident records a timeout.")])
    assert len(ops.read_calls) == 1 and turn.state["conversation"]["steps"] == 1


def test_model_failure_does_not_bypass_budget_via_legacy_llm(ops):
    turn, _ = run(ops, [call("query_logs", {"service": "summarize", "metric": "calls"}), None])
    assert turn.state["conversation"]["mode"] == "fallback"
    assert "couldn't finish" in turn.narration
    assert next(b for b in turn.blocks if b["kind"] == "stats")["items"][0]["value"] == 2
    assert ops.prepared == []


def test_no_key_uses_only_the_existing_data_fallback(ops):
    seen = []
    ops.runtime.answer_query = lambda question, **kwargs: seen.append(kwargs) or {"answer": "Observed keyword matches.", "evidence": []}
    turn, _ = run(ops, [], prompt="Tell me about lookup", available=False)
    assert turn.narration == "Observed keyword matches."
    assert seen == [{"allow_model": False}] and ops.conversation_router.requests == []
    assert turn.state["conversation"]["reason"] == "no_model_configured"


def test_history_is_bounded_and_does_not_replay_transport_tool_roles():
    rows = history([{"role": "user", "content": "x" * 5000}, {"role": "tool", "content": "not replayed"}] * 40
                   + [{"role": "user", "content": "current"}], "current")
    assert len(rows) <= 12 and sum(len(row["content"]) for row in rows) <= 14000
    assert all(row["role"] in {"user", "assistant"} for row in rows)


def test_invalid_backend_parameters_can_be_repaired_without_running_an_action(ops):
    def failed(*args, **kwargs):
        raise HTTPException(422, [{"field": "incident_id", "message": "Field required"}])
    ops.read = failed
    turn, _ = run(ops, [call("read_incident", {}), finish("Which incident should I inspect?", evidence=["E0"], results=[], kind="clarification")])
    assert turn.narration == "Which incident should I inspect?"
    assert '"status": 422' in ops.conversation_router.requests[1][0][-1]["content"]
    assert ops.prepared == []


def test_provider_refusal_is_preserved_without_forcing_more_tool_calls(ops):
    turn, _ = run(ops, [{"role": "assistant", "refusal": "I can't help with that request.", "content": None}])
    assert turn.state["conversation"]["refused"] and len(ops.conversation_router.requests) == 1
    assert ops.prepared == []


def test_step_limit_restricts_last_call_to_finish_and_preserves_observed_data(ops, monkeypatch):
    monkeypatch.setenv("ATANDRA_CHAT_MAX_STEPS", "2")
    turn, _ = run(ops, [call("query_logs", {"service": "summarize"}), call("query_logs", {"service": "summarize"})])
    assert turn.state["conversation"]["reason"] == "step_limit_reached"
    request = ops.conversation_router.requests[-1][1]
    assert [item["function"]["name"] for item in request["tools"]] == ["finish"]
    assert request["tool_choice"]["function"]["name"] == "finish"


@pytest.mark.parametrize("invalid", [
    {"id": "bad", "function": "not-an-object"},
    {"function": {"name": "finish", "arguments": "{}"}},
])
def test_malformed_provider_tool_protocol_falls_back_without_actions(ops, invalid):
    turn, _ = run(ops, [{"tool_calls": [invalid]}])
    assert turn.state["conversation"]["reason"] == "invalid_model_protocol"
    assert ops.prepared == []


def test_native_transport_preserves_tools_and_existing_chat_interface(tmp_path, monkeypatch):
    from atandra.l7_reasoning.governance import AuditLog, Budget
    from atandra.l7_reasoning.router import ModelRouter
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "groq:test-model")
    requests = []
    def transport(url, headers, body, timeout):
        requests.append(copy.deepcopy(body))
        return {"choices": [{"message": call("query_logs", {"metric": "calls"}) if body.get("tools") else {"content": "Plain answer"}}]}
    router = ModelRouter(Budget(2, 0), AuditLog(tmp_path / "audit.jsonl"), transport=transport)
    tools = [{"type": "function", "function": {"name": "query_logs", "parameters": {"type": "object"}}}]
    messages = [{"role": "user", "content": "Count calls"}]
    result = router.complete("conversation", messages, tools=tools, max_tokens=3000)
    assert result["tool_calls"][0]["function"]["name"] == "query_logs"
    assert requests[0]["tools"] == tools and requests[0]["parallel_tool_calls"] is False
    assert requests[0]["tool_choice"] == "auto" and requests[0]["max_completion_tokens"] == 3000
    assert requests[0]["model"] == "test-model"
    assert router.chat("conversation", messages) == "Plain answer"
    assert router.complete("conversation", messages, tools=tools) is None
    assert len(requests) == 2
    entries = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert entries[-1]["allowed"] is False and "budget" in entries[-1]["reason"]


def test_failed_native_transport_is_audited_and_returns_none(tmp_path, monkeypatch):
    from atandra.l7_reasoning.governance import AuditLog, Budget
    from atandra.l7_reasoning.router import ModelRouter
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "groq:test-model")
    def transport(*args):
        raise TimeoutError("Provider unavailable")
    path = tmp_path / "audit.jsonl"
    router = ModelRouter(Budget(1, 0), AuditLog(path), transport=transport)
    assert router.complete("conversation", [{"role": "user", "content": "Hello"}], tools=[]) is None
    assert "TimeoutError" in path.read_text()


def test_provider_error_cannot_echo_credentials_into_the_audit(tmp_path, monkeypatch):
    import io
    from urllib.error import HTTPError
    from atandra.l7_reasoning.governance import AuditLog, Budget
    from atandra.l7_reasoning.router import ModelRouter
    key = "private-test-credential"
    monkeypatch.setenv("GROQ_API_KEY", key)
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "groq:test-model")
    def transport(*args):
        raise HTTPError("https://provider.test", 401, "Unauthorized", {}, io.BytesIO(
            json.dumps({"error": "Rejected " + key}).encode()))
    path = tmp_path / "audit.jsonl"
    router = ModelRouter(Budget(1, 0), AuditLog(path), transport=transport)
    assert router.complete("conversation", [{"role": "user", "content": "Hello"}], tools=[]) is None
    assert key not in path.read_text() and "HTTPError" in path.read_text()


def test_openai_responses_replays_opaque_reasoning_and_native_tool_outputs(tmp_path, monkeypatch):
    from atandra.l7_reasoning.governance import AuditLog, Budget
    from atandra.l7_reasoning.router import ModelRouter
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "openai:test-reasoning-model")
    requests = []
    output = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque-continuation",
               "content": [{"type": "reasoning_text", "text": "Private reasoning must not be retained"}]},
              {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "query_logs", "arguments": "{}"}]
    def transport(url, headers, body, timeout):
        requests.append((url, copy.deepcopy(body)))
        return {"output": output}
    router = ModelRouter(Budget(2, 0), AuditLog(tmp_path / "audit.jsonl"), transport=transport)
    tools = [{"type": "function", "function": {"name": "query_logs", "parameters": {"type": "object"}}}]
    messages = [{"role": "system", "content": "Use verified evidence"}, {"role": "user", "content": "Count calls"}]
    reply = router.complete("conversation", messages, tools=tools, max_tokens=3000)
    assert reply["tool_calls"][0]["id"] == "call_1"
    assert "Private reasoning" not in json.dumps(reply)
    messages += [reply, {"role": "tool", "tool_call_id": "call_1", "content": '{"count":2}'}]
    router.complete("conversation", messages, tools=tools, tool_choice={"type": "function", "function": {"name": "query_logs"}})
    url, body = requests[1]
    assert url == "https://api.openai.com/v1/responses"
    assert body["store"] is False and body["include"] == ["reasoning.encrypted_content"]
    assert body["tool_choice"] == {"type": "function", "name": "query_logs"}
    assert body["input"][-1] == {"type": "function_call_output", "call_id": "call_1", "output": '{"count":2}'}
    assert body["input"][-3]["encrypted_content"] == "opaque-continuation"
    assert body["tools"][0]["strict"] is False
    assert requests[0][1]["max_output_tokens"] == 3000 and "messages" not in body


def test_responses_continuations_are_not_replayed_to_a_different_model():
    from atandra.l7_reasoning.router import _responses_input, _responses_message
    reply = _responses_message({"output": [{"type": "message", "role": "assistant", "content": [
        {"type": "refusal", "refusal": "I cannot help with that."}]}]}, "original-model")
    assert reply["refusal"] == "I cannot help with that."
    assert _responses_input([reply], "another-model") == []
