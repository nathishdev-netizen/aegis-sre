"""Optional AG-UI service for one local Atandra operator."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import threading
import logging
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from app.config import load_env

from ag_ui.core import (
    PROTOCOL_VERSION, RunAgentInput, RunErrorEvent, RunFinishedEvent, RunStartedEvent,
    StateSnapshotEvent, TextMessageContentEvent, TextMessageEndEvent,
    TextMessageStartEvent, ToolCallArgsEvent, ToolCallEndEvent, ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict
from atandra.user_access import UserAccess

from atandra.agent_actions import LocalOperations, configured_paths
from atandra.canvas import Turn
from atandra.conversation import respond
from atandra.l3_storage.store import ATANDRA_HOME
from atandra.server import AtandraApp


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    name: str
    password: str
    role: Literal["admin", "member"] = "member"
    projects: list[str] = []


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str


class ActiveChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool | None = None
    role: Literal["admin", "member"] | None = None
    projects: list[str] | None = None
    password: str | None = None


class TeamInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    members: list[str] = []


class IncidentAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    incident_id: str
    opened_at: str = ""
    assignee_type: Literal["user", "team"] | None = None
    assignee_id: str | None = None


# How long a gateway-signed identity is accepted. The gateway signs each request.
IDENTITY_MAX_AGE_S = 120


def actor_label(user: dict) -> str:
    """Who did it, as approvals and audit record it."""
    return user.get("email") or user.get("name") or user.get("id", "")


def focus_from(context) -> dict:
    """What the operator has open in the dashboard, sent by the workspace as agent context."""
    for item in context or []:
        if getattr(item, "description", "") == "atandra_focus":
            try:
                value = json.loads(item.value) if isinstance(item.value, str) else item.value
            except ValueError:
                return {}
            return value if isinstance(value, dict) else {}
    return {}


def create_app() -> FastAPI:
    load_env()
    service_token = os.environ["ATANDRA_GATEWAY_TOKEN"]
    operator_token = os.environ["ATANDRA_OPERATOR_TOKEN"]
    auth_enabled = os.getenv("ATANDRA_AUTH_ENABLED", "false").lower() == "true"
    if min(len(service_token), len(operator_token)) < 32 or service_token == operator_token:
        raise ValueError("Configure two distinct Atandra tokens of at least 32 characters")
    sources = configured_paths("ATANDRA_AGENT_SOURCES")
    repos = configured_paths("ATANDRA_AGENT_REPOS", directories=True)
    directory = Path(os.getenv("ATANDRA_AGENT_STATE_DIR", str(ATANDRA_HOME / "integration"))).expanduser()
    users = UserAccess()

    @asynccontextmanager
    async def lifespan(app):
        engine = AtandraApp()
        try:
            agent = LocalOperations(engine, sources, repos, directory)
            app.state.agent = agent
            # Resume what was being watched, off the startup path.
            threading.Thread(target=agent.resume_watching, daemon=True,
                             name="atandra-resume").start()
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

    def actor(request: Request) -> dict:
        if not auth_enabled:
            if request.headers.get("x-atandra-identity"):
                # The gateway signs users in but this service would treat them all as
                # the local administrator: refuse rather than fail open.
                raise HTTPException(503, "Sign-in is on in the gateway but off in the Atandra service."
                                         " Set ATANDRA_AUTH_ENABLED to the same value for both.")
            return {"id": "local-operator", "email": "", "name": "Local operator", "role": "admin", "projects": []}
        encoded, signature = request.headers.get("x-atandra-identity", "").split(".", 1) if "." in request.headers.get("x-atandra-identity", "") else ("", "")
        expected = hmac.new(service_token.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        if not encoded or not hmac.compare_digest(expected, signature):
            raise HTTPException(401, "Authentication required")
        try:
            data = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            # Signed per request, so a header copied off the internal network stops working.
            if abs(time.time() - float(data["iat"])) > IDENTITY_MAX_AGE_S:
                raise HTTPException(401, "Authentication required")
            return users.current(data["id"])
        except (ValueError, KeyError, TypeError):
            raise HTTPException(401, "Authentication required") from None

    def access(request: Request, *, write: bool = False) -> dict:
        user = actor(request)
        if auth_enabled and user["must_change_password"]:
            raise HTTPException(403, "Change your temporary password to continue")
        project = request.app.state.agent.engine.project
        ensure_project_access(user, project)
        if write and auth_enabled and user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return user

    def ensure_project_access(user: dict, project: str):
        if auth_enabled and project and not users.can_access(user, project):
            # Source keys are stable; a watched project may append a connector suffix.
            base_project = project.split(":", 1)[0]
            if not users.can_access(user, base_project):
                raise HTTPException(404, "Project not found")

    def authorize_query(user: dict, name: str, project: str):
        if auth_enabled and name in {"audit", "ports"} and user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        ensure_project_access(user, project)

    def state_for(request: Request, agent):
        user = actor(request)
        ensure_project_access(user, agent.engine.project)
        result = agent.state()
        if auth_enabled and user["role"] == "member":
            result["sources"] = [source for source in agent.sources if users.can_access(user, source)]
            result["projects"] = [project for project in result["projects"]
                                  if users.can_access(user, project["id"])
                                  or users.can_access(user, project["id"].split(":", 1)[0])]
            result["project_repository"] = ""
            result["repositories"] = []
            result["repository_details"] = []
            result["providers"] = {"providers": []}
            result["provider_profiles"] = []
        return result

    def read_access(request: Request) -> None:
        access(request)

    def write_access(request: Request) -> None:
        access(request, write=True)

    def service(request: Request) -> None:
        require_token(request, service_token)

    def admin(request: Request) -> dict:
        require_token(request, operator_token)
        user = access(request)
        if auth_enabled and user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return user

    @api.post("/internal/auth/login", dependencies=[Depends(service)])
    def auth_login(body: Login):
        return users.login(body.email, body.password)

    @api.get("/internal/auth/session", dependencies=[Depends(operator)])
    def auth_session(request: Request):
        return actor(request)

    @api.get("/internal/auth/users", dependencies=[Depends(admin)])
    def auth_users():
        return users.list_users()

    @api.post("/internal/auth/users", dependencies=[Depends(admin)], status_code=201)
    def auth_create_user(body: UserCreate):
        return users.create(body.email, body.name, body.password, body.role, body.projects)

    @api.patch("/internal/auth/users/{user_id}", dependencies=[Depends(admin)])
    def auth_change_user(user_id: str, body: ActiveChange):
        return users.update(user_id, active=body.active, role=body.role, projects=body.projects,
                            password=body.password)

    @api.get("/internal/auth/projects", dependencies=[Depends(admin)])
    def auth_projects(request: Request):
        agent = request.app.state.agent
        active = agent.engine.project.split(":", 1)[0] if agent.engine.project else ""
        registered = {project["id"] for project in agent.projects.list()}
        return sorted(set(agent.sources) | registered | ({active} if active else set()))

    @api.get("/internal/auth/teams", dependencies=[Depends(admin)])
    def auth_teams():
        return users.list_teams()

    @api.post("/internal/auth/teams", dependencies=[Depends(admin)], status_code=201)
    def auth_create_team(body: TeamInput):
        return users.save_team(body.name, body.members)

    @api.patch("/internal/auth/teams/{team_id}", dependencies=[Depends(admin)])
    def auth_update_team(team_id: str, body: TeamInput):
        return users.save_team(body.name, body.members, team_id)

    @api.delete("/internal/auth/teams/{team_id}", dependencies=[Depends(admin)])
    def auth_delete_team(team_id: str):
        users.delete_team(team_id)
        return {"ok": True}

    @api.post("/internal/auth/password", dependencies=[Depends(operator)])
    def auth_password(request: Request, body: PasswordChange):
        user = actor(request)
        users.change_password(user["id"], body.password)
        return {"ok": True}

    @api.get("/api/v1/agent/state", dependencies=[Depends(operator), Depends(read_access)])
    def state(request: Request):
        agent = request.app.state.agent
        with agent.operation():
            return state_for(request, agent)

    @api.get("/api/v1/health", dependencies=[Depends(operator), Depends(read_access)])
    def health(request: Request):
        return request.app.state.agent.engine.health()

    @api.get("/internal/healthz", dependencies=[Depends(service)])
    def internal_health(request: Request):
        return request.app.state.agent.engine.health()

    @api.get("/api/v1/events", dependencies=[Depends(operator), Depends(read_access)])
    async def telemetry(request: Request):
        agent = request.app.state.agent

        def snapshot():
            with agent.operation():
                return json.dumps(state_for(request, agent), separators=(",", ":"))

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

    @api.post("/api/v1/queries/{name}", dependencies=[Depends(operator), Depends(read_access)])
    def query(request: Request, name: str, args: dict):
        user = actor(request)
        return request.app.state.agent.read(name, args,
            _authorize=lambda project: authorize_query(user, name, project))

    @api.post("/api/v1/actions/{name}", dependencies=[Depends(operator), Depends(write_access)], status_code=201)
    def prepare(request: Request, name: str, args: dict):
        return request.app.state.agent.prepare(name, args, _actor=actor_label(actor(request)))

    @api.get("/api/v1/incident-assignment", dependencies=[Depends(operator), Depends(read_access)])
    def incident_assignment(request: Request, incident_id: str, opened_at: str = ""):
        agent = request.app.state.agent
        user = access(request)
        project = agent.engine.project
        row = next((item for item in agent.retained_incidents() if item.get("id") == incident_id
                    and str(item.get("opened_at") or "") == opened_at), None)
        if row is None:
            raise HTTPException(404, "Incident not found")
        assignment = agent.incident_assignment(project, incident_id, opened_at)
        options = {"users": [], "teams": []}
        if user["role"] == "admin":
            options["users"] = [{"id": item["id"], "name": item["name"], "email": item["email"]}
                                for item in users.list_users() if item["active"]]
            options["teams"] = users.list_teams()
        if assignment:
            if assignment["assignee_type"] == "user":
                target = next((item for item in users.list_users() if item["id"] == assignment["assignee_id"]), None)
                assignment["assignee_name"] = target["name"] if target else "Inactive user"
            else:
                target = next((item for item in users.list_teams() if item["id"] == assignment["assignee_id"]), None)
                assignment["assignee_name"] = target["name"] if target else "Deleted team"
        return {"assignment": assignment, "options": options, "can_assign": user["role"] == "admin"}

    @api.put("/api/v1/incident-assignment", dependencies=[Depends(operator)])
    def set_incident_assignment(request: Request, body: IncidentAssignment):
        user = access(request, write=True)
        agent = request.app.state.agent
        project = agent.engine.project
        if not any(item.get("id") == body.incident_id and str(item.get("opened_at") or "") == body.opened_at
                   for item in agent.retained_incidents()):
            raise HTTPException(404, "Incident not found")
        if not body.assignee_type and not body.assignee_id:
            return {"ok": True, "assignment": agent.set_incident_assignment(project, body.incident_id,
                body.opened_at, None, None, user["id"])}
        if not body.assignee_type or not body.assignee_id:
            raise HTTPException(422, "Choose a user or team")
        def has_project_access(target_user: dict) -> bool:
            return target_user["role"] == "admin" or users.can_access(target_user, project) or users.can_access(
                target_user, project.split(":", 1)[0])
        if body.assignee_type == "user":
            target = next((item for item in users.list_users() if item["id"] == body.assignee_id and item["active"]), None)
            if not target:
                raise HTTPException(422, "Choose an active user")
            if not has_project_access(target):
                raise HTTPException(422, "That user does not have access to this project")
        else:
            team = next((item for item in users.list_teams() if item["id"] == body.assignee_id), None)
            if not team:
                raise HTTPException(422, "Choose an existing team")
            members = [item for item in users.list_users() if item["active"] and item["id"] in team["members"]]
            if not any(has_project_access(item) for item in members):
                raise HTTPException(422, "That team has no active member with access to this project")
        assignment = agent.set_incident_assignment(project, body.incident_id, body.opened_at,
            body.assignee_type, body.assignee_id, user["id"])
        return {"ok": True, "assignment": assignment}

    @api.get("/api/v1/audit/download", dependencies=[Depends(operator), Depends(write_access)])
    def download(request: Request, window: Literal["1", "24h", "week", "month"] = "24h"):
        agent = request.app.state.agent
        with agent.operation():
            return HTMLResponse(agent.audit_html(window), headers={
                "Content-Disposition": 'attachment; filename="atandra-audit.html"',
                "Cache-Control": "no-store",
            })

    @api.get("/api/v1/approvals/{review_id}", dependencies=[Depends(operator), Depends(write_access)])
    def get_review(request: Request, review_id: str):
        return request.app.state.agent.review(review_id)

    @api.get("/api/v1/approvals", dependencies=[Depends(operator), Depends(write_access)])
    def approvals(request: Request):
        return request.app.state.agent.recent_approvals()

    @api.post("/api/v1/approvals/{review_id}/decision", dependencies=[Depends(operator), Depends(write_access)])
    def decide(request: Request, review_id: str, body: Decision):
        return request.app.state.agent.decide(review_id, body.decision, _actor=actor_label(actor(request)))

    @api.post("/internal/ag-ui/atandra")
    def run(request: Request, input_data: RunAgentInput):
        require_token(request, service_token)
        user = access(request)
        latest = input_data.messages[-1] if input_data.messages else None
        content = getattr(latest, "content", "")
        prompt = content if getattr(latest, "role", "") == "user" and isinstance(content, str) else ""
        if len(prompt) > 2000:
            raise HTTPException(422, "Message is too long")
        encoder = EventEncoder()
        ids = {"thread_id": input_data.thread_id, "run_id": input_data.run_id}

        focus = focus_from(input_data.context)

        def events():
            yield encoder.encode(RunStartedEvent(**ids, protocol_version=PROTOCOL_VERSION))
            if not prompt:
                yield encoder.encode(RunFinishedEvent(**ids))
                return
            try:
                turn = None
                for update in respond(request.app.state.agent, prompt, focus, input_data.messages,
                                      input_data.thread_id, input_data.run_id,
                                      allow_actions=(not auth_enabled or user["role"] == "admin"),
                                      actor=user):
                    if isinstance(update, Turn):
                        turn = update
                    else:
                        yield encoder.encode(StateSnapshotEvent(snapshot={"conversation": {
                            "mode": "model", "activity": update["activity"]}}))
                if turn is None:
                    raise RuntimeError("The conversation did not return a result")
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail)
                yield encoder.encode(RunErrorEvent(message=detail))
                return
            except Exception:
                logging.exception("Atandra agent run failed")
                yield encoder.encode(RunErrorEvent(message="The run could not be completed. Try again, or check the service log."))
                return
            yield encoder.encode(StateSnapshotEvent(snapshot=turn.state))
            message_id = uuid.uuid4().hex
            yield encoder.encode(TextMessageStartEvent(message_id=message_id, role="assistant"))
            yield encoder.encode(TextMessageContentEvent(message_id=message_id, delta=turn.narration[:8000]))
            yield encoder.encode(TextMessageEndEvent(message_id=message_id))
            # The backend selects the surface before any result blocks arrive.
            # Other blocks carry data or allowlisted display updates, never permission to execute writes.
            for block in [{"kind": "presentation", **turn.presentation}, *turn.blocks]:
                call = uuid.uuid4().hex
                yield encoder.encode(ToolCallStartEvent(tool_call_id=call, tool_call_name=f"show_{block['kind']}",
                                                        parent_message_id=message_id))
                yield encoder.encode(ToolCallArgsEvent(tool_call_id=call, delta=json.dumps(block, ensure_ascii=False, default=str)))
                yield encoder.encode(ToolCallEndEvent(tool_call_id=call))
                yield encoder.encode(ToolCallResultEvent(message_id=uuid.uuid4().hex, tool_call_id=call, content="shown"))
            yield encoder.encode(RunFinishedEvent(**ids))

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return api
