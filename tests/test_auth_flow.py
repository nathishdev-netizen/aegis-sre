"""Sign-in on: chat works for signed-in people, identities expire, and every
reviewed action records who asked and who decided."""

import asyncio
import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import pytest
from ag_ui.core import RunAgentInput
from fastapi import HTTPException

from atandra.agent_actions import LocalOperations
from atandra.contracts.events import RawRecord
from atandra.l1_ingestion.providers import ProviderRegistry
from atandra.server import AtandraApp
from atandra.user_access import UserAccess

OPERATOR, GATEWAY = "a" * 40, "b" * 40


class Provider:
    last_error = ""

    def query_logs(self, query):
        return [RawRecord("opik", "2026-12-11 10:00:01 INFO chatbot lookup.finished trace_id=trace-1",
                          service="chatbot", collected_at="2026-12-11T10:00:01Z")]

    def list_services(self):
        return [{"name": "chatbot"}]


def identity(user_id, issued=None):
    encoded = base64.urlsafe_b64encode(json.dumps(
        {"id": user_id, "iat": int(issued if issued is not None else time.time())}).encode()).decode().rstrip("=")
    return encoded + "." + hmac.new(GATEWAY.encode(), encoded.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def signed_in(tmp_path, monkeypatch):
    from app.core import llm
    from atandra.agui import create_app
    monkeypatch.setattr(llm, "is_available", lambda: False)
    for key, value in {"ATANDRA_OPERATOR_TOKEN": OPERATOR, "ATANDRA_GATEWAY_TOKEN": GATEWAY,
                       "ATANDRA_AUTH_ENABLED": "true", "ATANDRA_AGENT_SOURCES": "{}", "ATANDRA_AGENT_REPOS": "{}",
                       "ATANDRA_AGENT_STATE_DIR": str(tmp_path / "state"),
                       "ATANDRA_ACCESS_DB": str(tmp_path / "access.db"),
                       "ATANDRA_INITIAL_ADMIN_EMAIL": "admin@example.com",
                       "ATANDRA_INITIAL_ADMIN_PASSWORD": "correct-horse"}.items():
        monkeypatch.setenv(key, value)
    app = create_app()
    users = UserAccess(tmp_path / "access.db")
    admin = next(user for user in users.list_users() if user["role"] == "admin")
    member = users.create("member@example.com", "Member", "member-password", "member", ["paideia"])
    for user in (admin, member):
        with users.db() as db:
            db.execute("UPDATE users SET must_change_password=0 WHERE id=?", (user["id"],))
    engine = AtandraApp()
    engine._stop.set()
    engine._thread.join(timeout=2)
    engine.registry = ProviderRegistry(tmp_path / "providers.json")
    engine.registry.add({"name": "paideia", "kind": "opik", "api_key": "private-provider-key"})
    monkeypatch.setattr(engine.registry, "build", lambda name: Provider())
    operations = LocalOperations(engine, {}, {}, tmp_path / "integration")
    operations.provider_stream("paideia", "chatbot")
    yield app, operations, admin, member
    operations.close()
    engine.close()


def endpoint(app, path, method="POST"):
    return next(route.endpoint for route in app.routes if route.path == path and method in route.methods)


def request(operations, token, user_id=None, issued=None):
    headers = {"authorization": "Bearer " + token}
    if user_id:
        headers["x-atandra-identity"] = identity(user_id, issued)
    return SimpleNamespace(headers=headers, app=SimpleNamespace(state=SimpleNamespace(agent=operations)))


def chat(app, operations, user_id):
    response = endpoint(app, "/internal/ag-ui/atandra")(
        request(operations, GATEWAY, user_id),
        RunAgentInput(thread_id="t", run_id="r", state={}, tools=[], context=[], forwarded_props={},
                      messages=[{"id": "q1", "role": "user", "content": "What is being watched?"}]))

    async def collect():
        return "".join([chunk async for chunk in response.body_iterator])

    return asyncio.run(collect())


@pytest.mark.parametrize("who", ["admin", "member"])
def test_signed_in_chat_completes_for_admins_and_members(signed_in, who):
    app, operations, admin, member = signed_in
    stream = chat(app, operations, (admin if who == "admin" else member)["id"])
    assert "RUN_FINISHED" in stream and "RUN_ERROR" not in stream
    assert "paideia" in stream


def test_a_stale_or_unsigned_identity_is_refused(signed_in):
    app, operations, admin, _ = signed_in
    state = endpoint(app, "/api/v1/agent/state", "GET")
    with pytest.raises(HTTPException) as refused:
        state(request(operations, OPERATOR, admin["id"], issued=time.time() - 3600))
    assert refused.value.status_code == 401
    with pytest.raises(HTTPException) as refused:
        state(request(operations, OPERATOR))
    assert refused.value.status_code == 401
    assert state(request(operations, OPERATOR, admin["id"]))["atandra"]["project"] == "paideia:chatbot"


def test_reviewed_actions_record_who_asked_and_who_decided(signed_in):
    app, operations, admin, _ = signed_in
    prepared = endpoint(app, "/api/v1/actions/{name}")(
        request(operations, OPERATOR, admin["id"]), "project_create", {"name": "Checkout"})
    assert prepared["requested_by"] == "admin@example.com"
    decided = endpoint(app, "/api/v1/approvals/{review_id}/decision")(
        request(operations, OPERATOR, admin["id"]), prepared["id"], SimpleNamespace(decision="reject"))
    assert decided["decided_by"] == "admin@example.com" and decided["status"] == "rejected"


def test_the_service_refuses_signed_in_requests_when_its_own_sign_in_is_off(tmp_path, monkeypatch):
    from atandra.agui import create_app
    for key, value in {"ATANDRA_OPERATOR_TOKEN": OPERATOR, "ATANDRA_GATEWAY_TOKEN": GATEWAY,
                       "ATANDRA_AUTH_ENABLED": "false", "ATANDRA_AGENT_SOURCES": "{}", "ATANDRA_AGENT_REPOS": "{}",
                       "ATANDRA_ACCESS_DB": str(tmp_path / "access.db"),
                       # Too short for an account, which must not matter while sign-in is off.
                       "ATANDRA_INITIAL_ADMIN_EMAIL": "admin@example.com", "ATANDRA_INITIAL_ADMIN_PASSWORD": "short"}.items():
        monkeypatch.setenv(key, value)
    app = create_app()
    session = endpoint(app, "/internal/auth/session", "GET")
    with pytest.raises(HTTPException) as refused:
        session(request(SimpleNamespace(), OPERATOR, "someone"))
    assert refused.value.status_code == 503
    assert session(request(SimpleNamespace(), OPERATOR))["role"] == "admin"
