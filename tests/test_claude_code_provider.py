"""Claude Code as a routed provider. A scripted runner stands in for `claude -p`; no process, no network."""

import json
import stat

import pytest

from atandra.l7_reasoning import claude_code
from atandra.l7_reasoning.governance import AuditLog, Budget
from atandra.l7_reasoning.router import ModelRouter, _route_for
from tests.test_sre_conversation import ops  # noqa: F401  (shared fixture)


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    path = tmp_path / "claude"
    path.write_text("#!/bin/sh\nexit 1\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CLAUDE_BIN", str(path))
    monkeypatch.setenv("ATANDRA_DATA_DIR", str(tmp_path / "atandra"))
    return path


class Runner:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, cmd, prompt, timeout):
        self.calls.append((cmd, prompt))
        return self.outputs.pop(0)


def ok(**fields):
    return 0, json.dumps({"type": "result", "is_error": False, **fields}), ""


TOOLS = [{"type": "function", "function": {"name": "query_logs", "description": "Count log lines.",
                                           "parameters": {"type": "object"}}},
         {"type": "function", "function": {"name": "finish", "description": "Answer.",
                                           "parameters": {"type": "object"}}}]


def test_routing_is_configuration(monkeypatch):
    monkeypatch.delenv("ATANDRA_MODEL_CONVERSATION", raising=False)
    monkeypatch.setenv("ATANDRA_PROFILE", "dev")
    assert _route_for("conversation")[0] == "groq"
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:sonnet")
    assert _route_for("conversation") == ("claude_code", "sonnet")
    assert _route_for("explain_incident")[0] == "groq"  # only the chat moved
    monkeypatch.delenv("ATANDRA_MODEL_CONVERSATION")
    monkeypatch.setenv("ATANDRA_PROFILE", "claude")
    assert _route_for("explain_incident") == ("claude_code", "default")


def test_available_follows_the_binary_not_a_key(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:default")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert ModelRouter().available("conversation")
    monkeypatch.setenv("CLAUDE_BIN", str(tmp_path / "missing"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert not ModelRouter().available("conversation")


def test_tool_call_round_trip_has_no_tools_settings_or_mcp(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:sonnet")
    runner = Runner(ok(structured_output={"tool": "query_logs", "arguments": {"metric": "calls"}}))
    router = ModelRouter(Budget(5, 0), AuditLog(tmp_path / "audit.jsonl"), cli_runner=runner)
    messages = [{"role": "system", "content": "You are Atandra."},
                {"role": "user", "content": "How many calls?"},
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "query_logs", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": '{"evidence_id":"E1"}'}]
    reply = router.complete("conversation", messages, tools=TOOLS)
    call = reply["tool_calls"][0]
    assert call["function"]["name"] == "query_logs" and json.loads(call["function"]["arguments"]) == {"metric": "calls"}
    cmd, prompt = runner.calls[0]
    assert cmd[cmd.index("--tools") + 1] == "" and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--setting-sources") + 1] == "" and "--no-session-persistence" in cmd
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    system = cmd[cmd.index("--system-prompt") + 1]
    assert "You are Atandra." in system and "query_logs" in system
    assert json.loads(cmd[cmd.index("--json-schema") + 1])["properties"]["tool"]["enum"] == ["query_logs", "finish"]
    assert "How many calls?" in prompt and '{"evidence_id":"E1"}' in prompt


def test_forced_tool_choice_narrows_the_schema(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:default")
    runner = Runner(ok(structured_output={"tool": "finish", "arguments": {"answer": "ok"}}))
    router = ModelRouter(Budget(5, 0), AuditLog(tmp_path / "audit.jsonl"), cli_runner=runner)
    router.complete("conversation", [{"role": "user", "content": "x"}], tools=TOOLS,
                    tool_choice={"type": "function", "function": {"name": "finish"}})
    cmd, _ = runner.calls[0]
    assert json.loads(cmd[cmd.index("--json-schema") + 1])["properties"]["tool"]["enum"] == ["finish"]
    assert "--model" not in cmd  # "default" leaves Claude Code's own choice


def test_schema_and_plain_text_replies(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("ATANDRA_PROFILE", "claude")
    runner = Runner(ok(structured_output={"target": "chat"}), ok(result="Plain answer"))
    router = ModelRouter(Budget(5, 0), AuditLog(tmp_path / "audit.jsonl"), cli_runner=runner)
    schema = {"type": "object", "properties": {"target": {"type": "string"}}}
    assert json.loads(router.chat("present_response", [{"role": "user", "content": "x"}], response_schema=schema)) == {"target": "chat"}
    assert router.chat("explain_incident", [{"role": "user", "content": "x"}]) == "Plain answer"
    assert "--json-schema" not in runner.calls[1][0]


@pytest.mark.parametrize("output", [
    (1, "", "not logged in"),
    (0, json.dumps({"is_error": True, "result": "usage limit"}), ""),
    (0, json.dumps({"is_error": False, "structured_output": {"tool": "rm_rf", "arguments": {}}}), ""),
    (0, json.dumps({"is_error": False, "structured_output": {"tool": "finish", "arguments": "x"}}), ""),
])
def test_failures_are_audited_and_return_none(fake_claude, monkeypatch, tmp_path, output):
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:default")
    path = tmp_path / "audit.jsonl"
    router = ModelRouter(Budget(5, 0), AuditLog(path), cli_runner=Runner(output))
    assert router.complete("conversation", [{"role": "user", "content": "x"}], tools=TOOLS) is None
    assert "call failed: RuntimeError" in path.read_text()


def test_budget_still_governs_claude_code(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:default")
    runner = Runner(ok(result="one"), ok(result="two"))
    router = ModelRouter(Budget(1, 0), AuditLog(tmp_path / "audit.jsonl"), cli_runner=runner)
    assert router.chat("conversation", [{"role": "user", "content": "x"}]) == "one"
    assert router.chat("conversation", [{"role": "user", "content": "x"}]) is None
    assert len(runner.calls) == 1


def test_secrets_never_reach_claude_code(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GROQ_API_KEY", "ATANDRA_OPERATOR_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "login")
    monkeypatch.delenv("ATANDRA_CLAUDE_USE_API_KEY", raising=False)
    env = claude_code.environment()
    assert "secret" not in env.values() and env["CLAUDE_CODE_OAUTH_TOKEN"] == "login"
    monkeypatch.setenv("ATANDRA_CLAUDE_USE_API_KEY", "true")
    env = claude_code.environment()
    assert env["ANTHROPIC_API_KEY"] == "secret" and "GROQ_API_KEY" not in env


def test_full_conversation_runs_on_claude_code(fake_claude, monkeypatch, tmp_path, ops):
    """The real coordinator loop, served by the Claude Code provider."""
    from atandra.conversation import Conversation
    monkeypatch.setenv("ATANDRA_MODEL_CONVERSATION", "claude_code:default")
    runner = Runner(ok(structured_output={"tool": "query_logs", "arguments": {"service": "summarize", "metric": "calls"}}),
                    ok(structured_output={"tool": "finish", "arguments": {
                        "answer": "There were 2 calls.", "evidence_ids": ["E1"], "result_ids": ["E1"]}}))
    ops.conversation_router = ModelRouter(Budget(5, 0), AuditLog(tmp_path / "audit.jsonl"), cli_runner=runner)
    focus = {"view": "/logs", "view_key": "view-1", "revision": 8, "filters": {}}
    turn = list(Conversation(ops, "How many times summarize API called?", focus, [], "t:r").run())[-1]
    assert turn.narration == "There were 2 calls."
    assert turn.state["conversation"]["model"] == "claude_code:default"
