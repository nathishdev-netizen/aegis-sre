"""Optional AG-UI service for one local Aegis operator."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from app.config import load_env

from ag_ui.core import (
    PROTOCOL_VERSION, RunAgentInput, RunErrorEvent, RunFinishedEvent, RunStartedEvent,
    StateSnapshotEvent, TextMessageContentEvent, TextMessageEndEvent,
    TextMessageStartEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict

from aegis.agent_actions import LocalOperations, configured_paths
from aegis.l3_storage.store import AEGIS_HOME
from aegis.server import AegisApp


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]


AGENT_ACTIONS = {
    "attach_source", "attach_port", "combine", "detach", "analyze", "understand",
    "build_code_graph", "mark_purpose", "save_purpose", "suppress", "record_outcome",
    "draft_fix", "retry_fix", "apply_fix", "revert_fix",
}


def answer(agent: LocalOperations, prompt: str) -> tuple[str, dict]:
    command, _, argument = prompt.strip().partition(" ")
    argument = argument.strip()
    if command == "watch":
        pending = agent.prepare("attach_source", {"source_id": argument})
        return "Review the source change.", {"pending_approval": pending}
    if command == "action":
        operation, _, raw = argument.partition(" ")
        if operation not in AGENT_ACTIONS:
            return "Choose a dashboard control for this operation.", {}
        try:
            args = json.loads(raw) if raw else {}
        except ValueError:
            return "Provide the action parameters as a JSON object.", {}
        if not isinstance(args, dict):
            return "Provide the action parameters as a JSON object.", {}
        pending = agent.prepare(operation, args)
        return f"Review the {operation} request.", {"pending_approval": pending}

    queries = {
        "overview": None, "incidents": None, "incident": "incident_id",
        "explain": "incident_id", "investigate": "incident_id", "run": "run_id",
        "history": "query", "simulate": "target",
    }
    if command in queries:
        field = queries[command]
        result = agent.read(command, {field: argument} if field else {})
    elif prompt:
        result = agent.read("ask", {"query": prompt})
    else:
        return "Ask about the current run or use overview, incidents, or watch <source-id>.", {}
    if isinstance(result, dict) and isinstance(result.get("answer"), str):
        evidence = result.get("evidence") or []
        citations = "\n".join(f"- {line}" for line in evidence[:6])
        message = result["answer"] + (f"\n\nEvidence\n{citations}" if citations else "")
        return message[:8000], {}
    if isinstance(result, dict) and isinstance(result.get("hypothesis"), dict):
        hypothesis = result["hypothesis"]
        summary = (hypothesis.get("statement") or hypothesis.get("diagnosis")
                   or hypothesis.get("summary") or hypothesis.get("hypothesis"))
        if isinstance(summary, str):
            evidence = hypothesis.get("evidence_refs") or hypothesis.get("evidence") or []
            citations = "\n".join(f"- {line}" for line in evidence[:6])
            return (summary + (f"\n\nEvidence\n{citations}" if citations else ""))[:8000], {
                "investigation": hypothesis,
            }
    return json.dumps(result, ensure_ascii=False)[:8000], {}


def create_app() -> FastAPI:
    load_env()
    service_token = os.environ["AEGIS_GATEWAY_TOKEN"]
    operator_token = os.environ["AEGIS_OPERATOR_TOKEN"]
    if min(len(service_token), len(operator_token)) < 32 or service_token == operator_token:
        raise ValueError("Configure two distinct Aegis tokens of at least 32 characters")
    sources = configured_paths("AEGIS_AGENT_SOURCES")
    repos = configured_paths("AEGIS_AGENT_REPOS", directories=True)
    directory = Path(os.getenv("AEGIS_AGENT_STATE_DIR", str(AEGIS_HOME / "integration"))).expanduser()

    @asynccontextmanager
    async def lifespan(app):
        engine = AegisApp()
        try:
            agent = LocalOperations(engine, sources, repos, directory)
            app.state.agent = agent
            try:
                yield
            finally:
                agent.close()
        finally:
            engine.close()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def require_token(request: Request, token: str) -> None:
        actual = request.headers.get("authorization", "").encode()
        if not secrets.compare_digest(actual, f"Bearer {token}".encode()):
            raise HTTPException(401, "Authentication required")

    def operator(request: Request) -> None:
        require_token(request, operator_token)

    @api.get("/api/v1/agent/state", dependencies=[Depends(operator)])
    def state(request: Request):
        agent = request.app.state.agent
        with agent.operation():
            return agent.state()

    @api.get("/api/v1/health", dependencies=[Depends(operator)])
    def health(request: Request):
        return request.app.state.agent.engine.health()

    @api.get("/api/v1/events", dependencies=[Depends(operator)])
    async def telemetry(request: Request):
        agent = request.app.state.agent

        def snapshot():
            with agent.operation():
                return json.dumps(agent.state(), separators=(",", ":"))

        async def updates():
            previous = ""
            while not await request.is_disconnected():
                try:
                    state = await run_in_threadpool(snapshot)
                    if previous != state:
                        previous = state
                        yield f"event: state\ndata: {state}\n\n"
                    else:
                        yield ": heartbeat\n\n"
                except HTTPException as error:
                    if error.status_code != 409:
                        raise
                    yield ": busy\n\n"
                await asyncio.sleep(2)

        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @api.post("/api/v1/queries/{name}", dependencies=[Depends(operator)])
    def query(request: Request, name: str, args: dict):
        return request.app.state.agent.read(name, args)

    @api.post("/api/v1/actions/{name}", dependencies=[Depends(operator)], status_code=201)
    def prepare(request: Request, name: str, args: dict):
        return request.app.state.agent.prepare(name, args)

    @api.get("/api/v1/audit/download", dependencies=[Depends(operator)])
    def download(request: Request, window: Literal["1", "24h", "week", "month"] = "24h"):
        agent = request.app.state.agent
        with agent.operation():
            return HTMLResponse(agent.audit_html(window), headers={
                "Content-Disposition": 'attachment; filename="aegis-audit.html"',
                "Cache-Control": "no-store",
            })

    @api.get("/api/v1/approvals/{review_id}", dependencies=[Depends(operator)])
    def get_review(request: Request, review_id: str):
        return request.app.state.agent.review(review_id)

    @api.get("/api/v1/approvals", dependencies=[Depends(operator)])
    def approvals(request: Request):
        return request.app.state.agent.recent_approvals()

    @api.post("/api/v1/approvals/{review_id}/decision", dependencies=[Depends(operator)])
    def decide(request: Request, review_id: str, body: Decision):
        return request.app.state.agent.decide(review_id, body.decision)

    @api.post("/internal/ag-ui/aegis")
    def run(request: Request, input_data: RunAgentInput):
        require_token(request, service_token)
        latest = input_data.messages[-1] if input_data.messages else None
        content = getattr(latest, "content", "")
        prompt = content if getattr(latest, "role", "") == "user" and isinstance(content, str) else ""
        if len(prompt) > 2000:
            raise HTTPException(422, "Message is too long")
        encoder = EventEncoder()
        ids = {"thread_id": input_data.thread_id, "run_id": input_data.run_id}

        def events():
            yield encoder.encode(RunStartedEvent(**ids, protocol_version=PROTOCOL_VERSION))
            try:
                message, state_update = answer(request.app.state.agent, prompt)
            except HTTPException as exc:
                yield encoder.encode(RunErrorEvent(message=str(exc.detail)))
                return
            except Exception:
                logging.exception("Aegis agent run failed")
                yield encoder.encode(RunErrorEvent(message="Aegis could not complete the run."))
                return
            yield encoder.encode(StateSnapshotEvent(snapshot=state_update))
            message_id = uuid.uuid4().hex
            yield encoder.encode(TextMessageStartEvent(message_id=message_id, role="assistant"))
            yield encoder.encode(TextMessageContentEvent(message_id=message_id, delta=message))
            yield encoder.encode(TextMessageEndEvent(message_id=message_id))
            yield encoder.encode(RunFinishedEvent(**ids))

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return api
