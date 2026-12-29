"""Claude Code as a model provider: headless `claude -p` on a signed-in login.

The same arrangement the gmail-ops team uses. Claude Code runs with its
subscription login, not an API key, so ANTHROPIC_API_KEY and
ANTHROPIC_AUTH_TOKEN are removed from its environment unless
ATANDRA_CLAUDE_USE_API_KEY=true says otherwise.

Here Claude Code is only the model. Atandra keeps the loop, the tools and every
check on the answer (evidence IDs, one tool per step, the step limit), so the
conversation is governed the same way whichever provider serves it. Claude
Code itself gets no tools: built-in tools are off, no MCP server is loaded,
no user or project settings are read, and it runs in an empty directory under
the Atandra data dir, so no CLAUDE.md is picked up. Each call returns one
structured reply: a tool call, a schema-shaped object, or plain text.

Configuration:
  ATANDRA_MODEL_CONVERSATION=claude_code:default   chat only (model: default|sonnet|opus|haiku|<id>)
  ATANDRA_PROFILE=claude                           every task
  CLAUDE_BIN             path to the claude binary (default: on PATH, then ~/.local/bin/claude)
  ATANDRA_CLAUDE_TIMEOUT   seconds per call, default 180
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable

# Never handed to the Claude Code process. CLAUDE_CODE_OAUTH_TOKEN is kept:
# it is how a headless server holds the subscription login.
_SECRET = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.I)
_KEEP = {"CLAUDE_CODE_OAUTH_TOKEN"}


def binary() -> str | None:
    """The claude executable, or None when it is not installed."""
    for candidate in (os.environ.get("CLAUDE_BIN"), shutil.which("claude"),
                      str(Path.home() / ".local/bin/claude")):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def workdir() -> Path:
    path = Path(os.environ.get("ATANDRA_DATA_DIR", "~/.atandra")).expanduser() / "claude-code"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def environment() -> dict[str, str]:
    keep_api_key = os.environ.get("ATANDRA_CLAUDE_USE_API_KEY", "").lower() in {"1", "true", "yes"}
    env = {}
    for name, value in os.environ.items():
        if name in _KEEP or (keep_api_key and name in {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"}):
            env[name] = value
        elif not _SECRET.search(name):
            env[name] = value
    return env


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return "" if content is None else str(content)


def render(messages: list[dict], tools: list[dict] | None,
           tool_choice: str | dict = "auto") -> tuple[str, str]:
    """Turn a chat-completions history into a system prompt and one transcript."""
    system = [_text(m.get("content")) for m in messages if m.get("role") == "system"]
    names = _tool_names(tools, tool_choice)
    if tools:
        catalogue = "\n".join(
            f"- {item['function']['name']}: {item['function'].get('description', '')}\n"
            f"  parameters: {json.dumps(item['function'].get('parameters', {}), separators=(',', ':'))}"
            for item in tools if item["function"]["name"] in names)
        system.append(
            "You act only by choosing tools. Each reply is exactly one tool call, returned as the "
            "structured output {\"tool\": <name>, \"arguments\": <object matching its parameters>}. "
            "The backend runs the tool and shows you its result in the transcript.\n"
            f"Tools:\n{catalogue}")
    lines = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            continue
        if role == "tool":
            lines.append(f"[tool result {message.get('tool_call_id', '')}]\n{_text(message.get('content'))}")
            continue
        text = _text(message.get("content"))
        if text:
            lines.append(f"[{role}]\n{text}")
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            lines.append(f"[assistant called {fn.get('name', '')} as {call.get('id', '')}]\n{fn.get('arguments', '{}')}")
    if tools:
        lines.append("[next]\nReply with your next tool call." if len(names) > 1
                     else f"[next]\nReply by calling {names[0]}.")
    return "\n\n".join(system), "\n\n".join(lines)


def _tool_names(tools: list[dict] | None, tool_choice: str | dict) -> list[str]:
    names = [item["function"]["name"] for item in tools or []]
    if isinstance(tool_choice, dict):
        forced = (tool_choice.get("function") or {}).get("name")
        names = [name for name in names if name == forced] or names
    return names


def command(executable: str, system: str, schema: dict | None, model: str) -> list[str]:
    cmd = [executable, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
           "--setting-sources", "", "--no-session-persistence", "--system-prompt", system]
    if schema is not None:
        cmd += ["--json-schema", json.dumps(schema, separators=(",", ":"))]
    if model and model != "default":
        cmd += ["--model", model]
    return cmd


def _run(cmd: list[str], prompt: str, timeout: float) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout,
                          cwd=workdir(), env=environment())
    return proc.returncode, proc.stdout, proc.stderr


def complete(messages: list[dict], *, model: str, tools: list[dict] | None = None,
             tool_choice: str | dict = "auto", response_schema: dict | None = None,
             runner: Callable[[list[str], str, float], tuple[int, str, str]] | None = None) -> dict:
    """One Claude Code call, answered in the chat-completions message shape."""
    executable = binary()
    if executable is None:
        raise RuntimeError("claude binary not found (set CLAUDE_BIN)")
    system, prompt = render(messages, tools, tool_choice)
    names = _tool_names(tools, tool_choice)
    schema = response_schema
    if tools:
        schema = {"type": "object", "properties": {
            "tool": {"type": "string", "enum": names},
            "arguments": {"type": "object"}},
            "required": ["tool", "arguments"], "additionalProperties": False}
    timeout = float(os.environ.get("ATANDRA_CLAUDE_TIMEOUT", "180"))
    code, stdout, stderr = (runner or _run)(command(executable, system, schema, model), prompt, timeout)
    try:
        data = json.loads(stdout)
    except ValueError:
        raise RuntimeError(f"claude exited {code}: {(stderr or stdout)[:300]}") from None
    if code != 0 or data.get("is_error"):
        raise RuntimeError(f"claude exited {code}: {str(data.get('result') or stderr)[:300]}")
    if schema is None:
        return {"role": "assistant", "content": _text(data.get("result"))}
    output = data.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError("claude returned no structured output")
    if not tools:
        return {"role": "assistant", "content": json.dumps(output)}
    name, arguments = output.get("tool"), output.get("arguments")
    if name not in names or not isinstance(arguments, dict):
        raise RuntimeError("claude returned a malformed tool call")
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)}}]}
