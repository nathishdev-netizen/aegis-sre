"""Section 9 - the model router: no model hard-coded in any component.

Components ask for a TASK ("explain_incident", "answer_question"); the router
decides which provider and model serve it. Routing lives here and in the
environment, so switching providers is configuration, never a code change -
the doc's anti-pattern table calls hard-coded models out by name.

Provider economics, per the user's instruction: Groq's free-tier models are
the default for every task, so the paid OpenAI key is spent only when a task
is explicitly routed to it (or a comparison is requested). Both speak the
same chat-completions wire format, which keeps this file small.

Degrade, never block (P8): no key, no network, budget exhausted - the answer
is None and the caller carries on. Detection never depended on this layer.
"""

from __future__ import annotations

import re
import time

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable

from atandra.l7_reasoning import claude_code
from atandra.l7_reasoning.governance import AuditLog, Budget
from atandra.l2_normalization.redactor import redact

PROVIDERS = {
    "groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "key_env": "GROQ_API_KEY",
        "default_model": "openai/gpt-oss-120b",
    },
    "openai": {
        "url": "https://api.openai.com/v1/chat/completions",
        "key_env": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini",
    },
    # Headless Claude Code on its signed-in login, as the gmail-ops team runs
    # it. No key: available when the claude binary is. See claude_code.py.
    "claude_code": {
        "cli": True,
        "default_model": "default",
    },
}

# Task -> (provider, model). Overridable per task from the environment:
#   ATANDRA_MODEL_EXPLAIN_INCIDENT="openai:gpt-4o-mini"
# Model ids the Groq free tier actually serves. llama-3.3-70b-versatile was
# retired from it and now 404s as "does not exist or you do not have access",
# which reads like a permissions problem rather than a stale id.
ROUTES = {
    "explain_incident": ("groq", "openai/gpt-oss-120b"),
    "answer_question": ("groq", "openai/gpt-oss-120b"),
}


# Whole-profile switch, so moving off free models is one variable rather than
# one per task. ATANDRA_PROFILE=dev keeps everything on Groq's free tier (the
# default); ATANDRA_PROFILE=prod sends every task to the paid provider. A
# per-task ATANDRA_MODEL_<TASK> still wins over both - it is the finest-grained
# choice, and the finest-grained choice should never be overruled by a coarse
# one.
PROFILES = {
    "dev": {"provider": "groq", "model": "openai/gpt-oss-120b"},
    "prod": {"provider": "openai", "model": "gpt-4o-mini"},
    "claude": {"provider": "claude_code", "model": "default"},
}


def active_profile() -> str:
    name = os.environ.get("ATANDRA_PROFILE", "dev").strip().lower()
    return name if name in PROFILES else "dev"


def _route_for(task: str) -> tuple[str, str]:
    override = os.environ.get(f"ATANDRA_MODEL_{task.upper()}")
    if override and ":" in override:
        provider, model = override.split(":", 1)
        if provider in PROVIDERS:
            return provider, model
    profile = PROFILES[active_profile()]
    if profile["provider"] != "groq":
        return profile["provider"], profile["model"]
    if task in ROUTES:
        return ROUTES[task]
    return "groq", PROVIDERS["groq"]["default_model"]


# Models that reject any temperature but their default, learnt from their 400.
_DEFAULT_TEMPERATURE_ONLY: set[str] = set()


def _http_transport(url: str, headers: dict[str, str], body: dict[str, Any],
                    timeout: float) -> dict[str, Any]:
    # Groq sits behind Cloudflare, which refuses urllib's default
    # "Python-urllib/3.x" User-Agent with a bare "error code: 1010" - a 403
    # that looks exactly like a bad key and is not one. Identify ourselves.
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "User-Agent": "atandra/1.0 (+log-intelligence)", **headers},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _retry_after(exc: Exception, body: str, default: float) -> float:
    """How long the provider asked us to wait, in seconds.

    Groq returns Retry-After, and states the wait in the body besides
    ("Please try again in 41.9s"). Guessing a fixed delay under-waited and
    burned the one retry for nothing. Capped so a bad header cannot park an
    interactive click for minutes.
    """
    headers = getattr(exc, "headers", None)
    raw = ""
    if headers is not None:
        try:
            raw = headers.get("retry-after") or ""
        except Exception:
            raw = ""
    if raw:
        try:
            return max(1.0, min(90.0, float(raw)))
        except ValueError:
            pass
    match = re.search(r"try again in ([\d.]+)\s*s", body or "", re.I)
    if match:
        try:
            return max(1.0, min(90.0, float(match.group(1)) + 1.0))
        except ValueError:
            pass
    return max(1.0, min(90.0, default))


def _responses_input(messages: list[dict], model: str) -> list[dict]:
    """Translate our internal tool history, keeping encrypted reasoning on the backend."""
    items = []
    for message in messages:
        if message.get("_response_route") == model and isinstance(message.get("_response_output"), list):
            items.extend(message["_response_output"])
        elif message["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": message["tool_call_id"],
                          "output": message["content"]})
        else:
            if message.get("content"):
                items.append({"role": message["role"], "content": message["content"]})
            for call in message.get("tool_calls") or []:
                items.append({"type": "function_call", "call_id": call["id"], **call["function"]})
    return items


def _responses_message(response: dict, model: str) -> dict:
    output, calls, text, refusals = [], [], [], []
    for item in response["output"]:
        kind = item.get("type")
        if kind == "reasoning":
            # Replay only the opaque continuation, never raw private reasoning.
            output.append({key: item[key] for key in ("type", "id", "summary", "encrypted_content") if key in item})
        elif kind == "function_call":
            output.append(item)
            calls.append({"id": item["call_id"], "type": "function", "function": {
                "name": item["name"], "arguments": item["arguments"]}})
        elif kind == "message":
            output.append(item)
            for content in item.get("content", []):
                if content.get("type") == "output_text":
                    text.append(content["text"])
                elif content.get("type") == "refusal":
                    refusals.append(content["refusal"])
    return {"role": "assistant", "content": "\n".join(text) or None, "tool_calls": calls,
            "refusal": "\n".join(refusals) or None, "_response_output": output, "_response_route": model}


class ModelRouter:
    def __init__(self, budget: Budget | None = None, audit: AuditLog | None = None,
                 transport: Callable[..., dict[str, Any]] | None = None,
                 timeout_s: float = 45.0,
                 cli_runner: Callable[[list[str], str, float], tuple[int, str, str]] | None = None) -> None:
        self.budget = budget or Budget()
        self.audit = audit or AuditLog()
        self._transport = transport or _http_transport
        self._cli_runner = cli_runner
        self.timeout_s = timeout_s

    def available(self, task: str = "explain_incident") -> bool:
        provider, _ = _route_for(task)
        if PROVIDERS[provider].get("cli"):
            return claude_code.binary() is not None
        return bool(os.environ.get(PROVIDERS[provider]["key_env"]))

    def chat(self, task: str, messages: list[dict[str, str]],
             purpose: str = "", provider: str | None = None,
             model: str | None = None, response_schema: dict | None = None,
             max_tokens: int | None = None) -> str | None:
        """One governed model call. None means unavailable or refused - the
        caller must have a path that lives without an answer."""
        message = self.complete(task, messages, purpose=purpose, provider=provider, model=model,
                                response_schema=response_schema, max_tokens=max_tokens)
        content = message.get("content") if message else None
        return content if isinstance(content, str) else None

    def complete(self, task: str, messages: list[dict[str, Any]],
                 purpose: str = "", provider: str | None = None, model: str | None = None,
                 response_schema: dict | None = None, max_tokens: int | None = None,
                 tools: list[dict] | None = None, tool_choice: str | dict = "auto") -> dict | None:
        """The same governed transport, with native tool calls when requested."""
        routed_provider, routed_model = _route_for(task)
        provider = provider or routed_provider
        model = model or routed_model
        spec = PROVIDERS.get(provider)
        if spec is None:
            return None
        if spec.get("cli"):
            return self._complete_cli(task, messages, purpose, model, response_schema, tools, tool_choice)
        key = os.environ.get(spec["key_env"], "")

        decision = self.budget.request() if key else None
        # Audited BEFORE the attempt: a crash mid-call still leaves a record.
        self.audit.record(
            task=task, provider=provider, model=model, purpose=purpose,
            allowed=bool(key and decision and decision.allowed),
            reason="no api key" if not key else (decision.reason if decision else ""),
        )
        if not key or not decision or not decision.allowed:
            return None

        # Free tiers meter tokens per minute, and a multi-step investigation
        # will hit that ceiling mid-loop. One patient retry turns a hard
        # failure into a pause, which is what the user actually wants.
        for attempt in range(3):
            try:
                body_out = {"model": model, "messages": messages}
                if response_schema is not None:
                    body_out["response_format"] = {"type": "json_schema", "json_schema": {
                        "name": "response_presentation", "strict": True, "schema": response_schema}}
                if max_tokens is not None:
                    body_out["max_completion_tokens"] = max_tokens
                if tools is not None:
                    body_out.update(tools=tools, tool_choice=tool_choice, parallel_tool_calls=False)
                responses = provider == "openai" and tools is not None
                url = spec["url"]
                if responses:
                    url = url.removesuffix("/chat/completions") + "/responses"
                    body_out = {"model": model, "input": _responses_input(messages, model),
                                "tools": [{"type": "function", **item["function"], "strict": False} for item in tools],
                                "tool_choice": ({"type": "function", "name": tool_choice["function"]["name"]}
                                                if isinstance(tool_choice, dict) else tool_choice),
                                "parallel_tool_calls": False, "store": False,
                                "include": ["reasoning.encrypted_content"]}
                    if max_tokens is not None:
                        body_out["max_output_tokens"] = max_tokens
                if model not in _DEFAULT_TEMPERATURE_ONLY:
                    body_out["temperature"] = 0.2
                response = self._transport(
                    url, {"Authorization": f"Bearer {key}"},
                    body_out, self.timeout_s,
                )
                return _responses_message(response, model) if responses else response["choices"][0]["message"]
            except Exception as exc:
                body = ""
                reader = getattr(exc, "read", None)
                if reader is not None:
                    try:
                        body = reader().decode("utf-8", "replace")
                    except Exception:
                        body = ""
                # Match the STATUS, not the prose. Groq answers a rate
                # limit with "HTTP Error 429: Too Many Requests" and the
                # words "rate limit" appear nowhere in it - and the body has
                # already been consumed by the read above, so a second look
                # finds an empty string. The retry never fired, and two
                # governed calls in quick succession killed the request
                # instead of waiting.
                status = getattr(exc, "code", None)
                # Some models (OpenAI's gpt-6-luna) accept only their default
                # temperature and answer anything else with a 400. Drop it,
                # remember that for this model, and ask again.
                if status == 400 and "temperature" in body.lower() \
                        and model not in _DEFAULT_TEMPERATURE_ONLY:
                    _DEFAULT_TEMPERATURE_ONLY.add(model)
                    continue
                limited = status == 429 or "rate limit" in body.lower() \
                    or "too many requests" in str(exc).lower()
                # A DAILY quota does not refill in 90s. Waiting for it held the
                # work lock for three minutes per click and every other click
                # answered "Atandra is busy" - for a retry that could not work.
                daily = bool(re.search(r"per day|\(RPD\)|\(TPD\)", body, re.I))
                if attempt < 2 and limited and not daily:
                    # The provider says how long to wait; a fixed 20s guess
                    # was often short of it, so the retry failed and the
                    # raw "HTTP Error 429" reached the user. Free tiers meter
                    # TOKENS per minute, and one Propose-fix call carrying
                    # code excerpts can exhaust a minute's budget by itself.
                    wait = _retry_after(exc, body, default=20.0 * (attempt + 1))
                    self.audit.record(
                        task=task, provider=provider, model=model,
                        purpose=purpose, allowed=True,
                        reason=f"rate limited - waiting {wait:.0f}s "
                               f"(attempt {attempt + 1} of 2)")
                    time.sleep(wait)
                    continue
                self.audit.record(task=task, provider=provider, model=model,
                                  purpose=purpose, allowed=True,
                                  reason=f"call failed: {exc.__class__.__name__}" +
                                  (f": {redact(body.replace(key, '<SECRET>'))[:300]}" if body else ""))
                return None
        return None

    def _complete_cli(self, task, messages, purpose, model, response_schema, tools, tool_choice):
        """Claude Code: the same budget and audit, a local process instead of HTTP."""
        provider = "claude_code"
        found = claude_code.binary() is not None
        decision = self.budget.request() if found else None
        self.audit.record(
            task=task, provider=provider, model=model, purpose=purpose,
            allowed=bool(found and decision and decision.allowed),
            reason="claude binary not found" if not found else (decision.reason if decision else ""),
        )
        if not found or not decision or not decision.allowed:
            return None
        try:
            return claude_code.complete(messages, model=model, tools=tools, tool_choice=tool_choice,
                                        response_schema=response_schema, runner=self._cli_runner)
        except Exception as exc:
            self.audit.record(task=task, provider=provider, model=model, purpose=purpose, allowed=True,
                              reason=f"call failed: {exc.__class__.__name__}: {redact(str(exc))[:300]}")
            return None
