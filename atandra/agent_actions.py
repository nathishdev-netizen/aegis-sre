"""Operator actions shared by the local dashboard API and the AG-UI agent."""

from __future__ import annotations

import fcntl
import hashlib
import inspect
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, get_type_hints

from fastapi import HTTPException
from pydantic import ConfigDict, ValidationError, create_model, validate_call

from atandra.l3_storage.store import ATANDRA_HOME
from atandra.l2_normalization.redactor import redact
from atandra.l4_understanding.flowspec import FlowSpec, synthesize_critical
from atandra.mcp_server import AtandraMcp
from atandra.projects import ProjectError, ProjectRegistry
from atandra.server import AtandraApp
from app.core.audit import AuditReport, render_html
from app.core.discovery import discover_listening_ports
from app.core.state import RuntimeState
from app.core.fileio import write_text_atomic

CONNECTOR_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}", re.ASCII)
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,99}", re.ASCII)
MAX_SECRET = 8192
# Actions whose request may carry a secret (an API key, an access token): it is
# taken out before anything is validated, stored or shown.
SECRET_ACTIONS = ("connector_add", "repo_add")
# Actions that work on a repository. Without one named, they use the
# repository linked to the open project.
REPO_ACTIONS = ("analyze", "build_code_graph", "draft_fix", "apply_fix")
PROJECT_ACTIONS = ("project_create", "project_rename", "project_source_add", "project_source_remove",
                   "project_repo_link", "project_repo_unlink", "project_remove")


def parse_environment(text: str) -> dict[str, str]:
    """"OPIK_WORKSPACE=team, OPIK_URL_OVERRIDE=https://..." -> a mapping."""
    values = {}
    for part in filter(None, (piece.strip() for piece in str(text or "").split(","))):
        key, sep, value = part.partition("=")
        if not sep or not ENV_NAME.fullmatch(key.strip()):
            raise HTTPException(422, "Environment must be NAME=value pairs separated by commas")
        values[key.strip()] = value.strip()
    return values


def configured_paths(variable: str, *, directories: bool = False) -> dict[str, Path]:
    values = json.loads(os.environ.get(variable, "{}"))
    if not isinstance(values, dict):
        raise ValueError(f"{variable} must be a JSON object")
    paths = {}
    for name, value in values.items():
        if (not isinstance(value, str) or not 0 < len(name) <= 100 or not name.isascii()
                or not name.replace("-", "").replace("_", "").isalnum()):
            raise ValueError(f"{variable} must map safe IDs to paths")
        path = Path(value).expanduser().resolve(strict=True)
        if not (path.is_dir() if directories else path.is_file()):
            raise ValueError(f"Invalid path for {name} in {variable}")
        paths[name] = path
    return paths


def redact_runtime(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_runtime(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_runtime(item) for key, item in value.items()}
    return value


class LocalOperations:
    def __init__(self, engine: AtandraApp, sources: dict[str, Path],
                 repos: dict[str, Path], directory: Path):
        self.engine = engine
        self.runtime = RuntimeState(state_dir=directory, sanitize_line=redact)
        self.runtime.dev_mode = False
        self.engine.runtime = self.runtime
        self.sources = sources
        # Repositories from the environment, plus those added from the dashboard.
        self.env_repos = repos
        from atandra.repos import RepoRegistry
        self.repo_store = RepoRegistry()
        self._sync_interpreters()
        self.provider_profiles = json.loads(os.environ.get("ATANDRA_AGENT_PROVIDER_PROFILES", "{}"))
        if not isinstance(self.provider_profiles, dict):
            raise ValueError("ATANDRA_AGENT_PROVIDER_PROFILES must be a JSON object")
        self.lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="atandra-action")
        self.revision = 0
        self.boot = uuid.uuid4().hex
        from atandra.l7_reasoning.governance import Budget
        from atandra.l7_reasoning.router import ModelRouter
        self.conversation_router = ModelRouter(
            budget=Budget(max_calls=max(1, int(os.getenv("ATANDRA_CHAT_MAX_MODEL_CALLS", "100"))), min_interval_s=.2),
            audit=engine.router.audit)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lease = (directory / "worker.lock").open("a")
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lease.close()
            raise RuntimeError("An Atandra integration worker already owns this state directory") from None
        self.db = directory / "operations.db"
        # What the operator chose to watch, so a restart resumes it instead of
        # coming back blind until someone notices and clicks Watch again.
        self.watching_file = directory / "watching.json"
        self.backups = (directory / "backups").resolve()
        with self.database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY, operation TEXT NOT NULL, args TEXT NOT NULL,
                preview TEXT NOT NULL, project TEXT NOT NULL, boot TEXT NOT NULL,
                revision INTEGER NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL,
                decision TEXT, decided_at REAL, result TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS incident_assignments (
                project TEXT NOT NULL, incident_id TEXT NOT NULL, opened_at TEXT NOT NULL DEFAULT '',
                assignee_type TEXT NOT NULL CHECK(assignee_type IN ('user','team')),
                assignee_id TEXT NOT NULL, updated_by TEXT NOT NULL, updated_at REAL NOT NULL,
                PRIMARY KEY(project, incident_id, opened_at)
            )""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(approvals)")}
            for column in ("requested_by", "decided_by"):
                if column not in columns:
                    # Who asked and who decided, for approvals recorded from now on.
                    db.execute(f"ALTER TABLE approvals ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE approvals SET status='stale' WHERE status='pending'")
            db.execute("UPDATE approvals SET status='interrupted' WHERE status='executing'")
        self.projects = ProjectRegistry(self.db)
        with self.database() as db:
            known = {row[0] for row in db.execute(
                "SELECT project FROM approvals UNION SELECT project FROM incident_assignments")}
        self.projects.adopt(ATANDRA_HOME / "projects", set(sources),
                            {row["name"] for row in engine.providers()["providers"]}, known)
        self.reads = {
            "overview": self.overview, "incidents": self.incidents,
            "incident": self.incident, "run": self.run, "history": self.history,
            "ask": self.runtime.answer_query, "explain": engine.explain,
            "investigate": engine.investigate, "simulate": engine.simulate,
            "code_flow": engine.code_flow,
            "verify_fix": engine.verify_fix, "proposal": engine.proposal,
            "ports": discover_listening_ports, "audit": self.audit, "block": self.block,
        }
        self.actions = {
            "attach_source": self.attach_source, "attach_port": self.attach_port,
            "combine": self.combine, "detach": self.detach,
            "demo": self.demo, "reset": self.runtime.reset, "ingest": self.ingest,
            "live_brief": self.runtime.set_dev_mode,
            "analyze": self.analyze, "understand": engine.understand,
            "build_code_graph": self.build_code_graph, "mark_purpose": self.suggest_purpose,
            "save_purpose": self.save_purpose,
            "suppress": engine.suppress, "record_outcome": engine.record_outcome,
            "draft_fix": self.draft_fix, "retry_fix": engine.retry_fix,
            "apply_fix": self.apply_fix, "revert_fix": self.revert_fix,
            "connector_add": self.connector_add,
            "repo_add": self.repo_add, "repo_update": self.repo_update,
            "repo_remove": self.repo_remove, "repo_settings": self.repo_settings,
            "provider_add": self.provider_add, "provider_check": engine.check_provider,
            "provider_services": engine.provider_services,
            "provider_stream": self.provider_stream, "provider_remove": engine.remove_provider,
            "wipe_project": self.wipe_project,
            "project_open": self.project_open, "project_create": self.project_create,
            "project_rename": self.project_rename, "project_source_add": self.project_source_add,
            "project_source_remove": self.project_source_remove,
            "project_repo_link": self.project_repo_link, "project_repo_unlink": self.project_repo_unlink,
            "project_remove": self.project_remove,
        }
        config = ConfigDict(strict=True)
        self.forms = {}
        for name, fn in self.actions.items():
            types = get_type_hints(fn)
            self.forms[name] = create_model(name, __config__=ConfigDict(strict=True, extra="forbid"), **{
                key: (types[key], ... if param.default is inspect.Parameter.empty else param.default)
                for key, param in inspect.signature(fn).parameters.items()
                if not key.startswith("_")
            })
        self.action_schemas = {name: form.model_json_schema() for name, form in self.forms.items()}
        # Not a form field: it is taken out of the request before anything is
        # validated, stored or shown, and kept in memory until the review is decided.
        for action in SECRET_ACTIONS:
            self.action_schemas[action]["properties"]["secret"] = {
                "type": "string", "title": "Secret", "format": "password", "writeOnly": True}
        self.secrets: dict[str, tuple[str, float]] = {}
        self.read_schemas = {}
        for name, fn in self.reads.items():
            types = get_type_hints(fn)
            form = create_model("read_" + name, __config__=ConfigDict(strict=True, extra="forbid"), **{
                key: (types.get(key, str), ... if param.default is inspect.Parameter.empty else param.default)
                for key, param in inspect.signature(fn).parameters.items()})
            self.read_schemas[name] = form.model_json_schema()
        self.reads = {name: validate_call(fn, config=config) for name, fn in self.reads.items()}

    @contextmanager
    def database(self):
        db = sqlite3.connect(self.db)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # How long a request waits for the lock before answering "busy". Every open
    # dashboard rebuilds its state under this lock every 2s (~0.2s each), so
    # refusing instantly made clicks and chat lookups that merely collided with
    # a refresh fail at random. A short wait absorbs that; work that really
    # holds the lock longer (an approved fix running) still answers busy.
    LOCK_WAIT_S = float(os.getenv("ATANDRA_LOCK_WAIT_S", "5"))

    @contextmanager
    def operation(self):
        if not self.lock.acquire(timeout=self.LOCK_WAIT_S):
            raise HTTPException(409, "Atandra is busy. Try again shortly.")
        try:
            yield
        finally:
            self.lock.release()

    def close(self):
        self.executor.shutdown(wait=True)
        self.runtime.reset()
        self.lease.close()

    def check_scope(self, project: str | None, revision: int | None):
        if (project is not None and self.engine.project != project) or (revision is not None and self.revision != revision):
            raise HTTPException(409, "The source or workspace changed during this request. Ask again using the current view.")

    def read(self, name: str, args: dict, *, _project: str | None = None, _revision: int | None = None,
             _authorize=None):
        method = self.reads.get(name)
        if method is None:
            raise HTTPException(404, "Unknown query")
        with self.operation():
            if _authorize is not None:
                _authorize(self.engine.project)
            self.check_scope(_project, _revision)
            try:
                result = method(**args)
                return redact_runtime(result) if name in {"ask", "audit"} else result
            except ValidationError as exc:
                raise HTTPException(422, self.validation_errors(exc)) from None

    @staticmethod
    def validation_errors(exc: ValidationError):
        return [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]}
                for e in exc.errors(include_input=False, include_url=False)]

    def prepare(self, name: str, args: dict, *, _project: str | None = None,
                _revision: int | None = None, _request_key: str | None = None, _actor: str = "") -> dict:
        if name not in self.actions:
            raise HTTPException(404, "Unknown action")
        # The operator supplies only public parameters. File paths, patches,
        # provider credentials and restore records are resolved by this service.
        with self.operation():
            self.check_scope(_project, _revision)
            secret = ""
            if name in SECRET_ACTIONS:
                args = dict(args)
                secret = args.pop("secret", "") or ""
                if not isinstance(secret, str) or len(secret) > MAX_SECRET:
                    raise HTTPException(422, "The secret must be text of at most 8192 characters")
                now = time.time()
                self.secrets = {k: v for k, v in self.secrets.items() if v[1] > now}
            try:
                args = self.forms[name].model_validate(args).model_dump()
            except ValidationError as exc:
                raise HTTPException(422, self.validation_errors(exc)) from None
            if name in REPO_ACTIONS and not args["repo_id"]:
                # Resolved now, so the reviewer sees which repository it is.
                args["repo_id"] = self.project_repo()
            if name in SECRET_ACTIONS:
                args["_credential"] = bool(secret)
            if name == "ingest":
                if len(args["line"]) > 65536:
                    raise HTTPException(422, "Log line is too large")
                args["line"] = redact(args["line"])
            key = hashlib.sha256(f"{self.boot}:{_request_key}".encode()).hexdigest()[:32] if _request_key else uuid.uuid4().hex
            if _request_key:
                with self.database() as db:
                    prior = db.execute("SELECT operation,args FROM approvals WHERE id=?", (key,)).fetchone()
                if prior:
                    if prior["operation"] != name or json.loads(prior["args"]) != args:
                        raise HTTPException(409, "This request already prepared a different action")
                    return self.review(key)
            preview = self.preview(name, args)
            with self.database() as db:
                count = db.execute(
                    "SELECT count(*) FROM approvals WHERE status='pending' AND expires>?",
                    (time.time(),),
                ).fetchone()[0]
                if count >= 128:
                    raise HTTPException(429, "Too many pending approvals")
                db.execute("""INSERT INTO approvals
                    (id,operation,args,preview,project,boot,revision,expires,status,requested_by)
                    VALUES (?,?,?,?,?,?,?,?,'pending',?)""",
                    (key, name, json.dumps(args), json.dumps(preview), self.engine.project,
                     self.boot, self.revision, time.time() + 300, _actor))
            if secret:
                self.secrets[key] = (secret, time.time() + 300)
            return self.review(key)

    def preview(self, name: str, args: dict) -> dict:
        if "incident_id" in args and not re.fullmatch(r"[\w-]{1,100}", args["incident_id"], re.ASCII):
            raise HTTPException(422, "Invalid incident ID")
        if name == "attach_source" or name == "combine":
            self.path(self.sources, args.get("source_id"))
        if name in REPO_ACTIONS:
            if not args.get("repo_id"):
                raise HTTPException(422, "Choose a repository, or link one to this project under Sources")
            self.path(self.repos, args.get("repo_id"))
        extra = {}
        if name == "project_open" or name in PROJECT_ACTIONS:
            extra.update(self.project_preview(name, args))
        if name == "attach_port":
            extra["port_identity"] = self.port_identity(args["port"])
        if name == "provider_stream":
            for value in (args["name"], args["service"]):
                if value in {".", ".."} or any(part in value for part in ("/", "\\", "\x00")):
                    raise HTTPException(422, "Invalid provider or service name")
        if name == "apply_fix":
            self.require_writable(args["repo_id"])
            extra.update(self.patch_preview(args["incident_id"], args["repo_id"]))
            from atandra.l8_action import publish
            repo = self.path(self.repos, args["repo_id"])
            if publish.enabled() and publish.is_git_repo(repo):
                # Said before approval, because it leaves this machine.
                pushing = os.environ.get("ATANDRA_PUSH_FIXES", "true").lower() not in {"0", "false", "no"}
                try:
                    target = publish.check_target(
                        repo, str(args.get("push_to") or "").strip() or publish.default_target(repo))
                except ValueError as exc:
                    raise HTTPException(422, str(exc))
                url = publish.target_url(repo, target)
                where = target if url in ("", target) else f"{target} ({url})"
                account = str(args.get("push_as") or "").strip() or publish.default_account(repo)
                if account and pushing:
                    try:
                        publish.account_token(account)      # logged in? (token not kept)
                    except ValueError as exc:
                        raise HTTPException(422, str(exc))
                as_whom = f" as {account}" if account else " as gh's active account"
                extra["publishes_to"] = (f"commit on branch {publish.branch_name()}"
                                         + (f", pushed to {where}{as_whom}" if pushing else " (not pushed)"))
        if name == "revert_fix":
            extra.update(self.restore_record(args["applied_action_id"]))
            self.require_writable(extra["repo_id"])
        if name == "repo_add":
            extra.update(self.repo_preview(args))
        if name == "repo_settings":
            from atandra.repos import RepoError
            try:
                extra["python"] = self.repo_store.python(args["python"].strip()) or "found automatically"
            except RepoError as exc:
                raise HTTPException(422, str(exc)) from None
            extra["writes"] = bool(args["writable"])
        if name in {"repo_update", "repo_remove", "repo_settings"}:
            entry = self.repo_store.get(args["name"])
            if entry is None:
                raise HTTPException(422, "Choose a repository added from the dashboard"
                                         " (ones set in the environment are managed there)")
            extra["target"] = entry.get("url") or entry.get("path")
        if name == "save_purpose":
            extra.update(self.purpose_draft(args["draft_action_id"]))
        if name == "connector_add":
            extra.update(self.connector_preview(args))
        if name == "wipe_project":
            if args["project"] != args["confirm_name"]:
                raise HTTPException(422, "Confirm the exact project name")
            root = (ATANDRA_HOME / "projects").resolve()
            path = root / args["project"]
            if not path.is_dir() or path.resolve() != path or path.parent != root:
                raise HTTPException(422, "Choose an existing project")
            st = path.stat()
            extra["directory_identity"] = [st.st_dev, st.st_ino]
        return {"parameters": {k: v for k, v in args.items() if not k.startswith("_")}, **extra}

    def review(self, key: str) -> dict:
        with self.database() as db:
            db.execute("UPDATE approvals SET status='expired' WHERE id=? AND status='pending' AND expires<=?",
                       (key, time.time()))
            row = db.execute("SELECT * FROM approvals WHERE id=?", (key,)).fetchone()
        if row is None:
            raise HTTPException(404, "Approval not found")
        return {"id": key, "operation": row["operation"], "project": row["project"],
                "review": json.loads(row["preview"]), "status": row["status"],
                "expires_at": row["expires"], "decision": row["decision"],
                "decided_at": row["decided_at"],
                "requested_by": row["requested_by"], "decided_by": row["decided_by"],
                # Incident ids restart at INC-1 every run, so a review from an
                # earlier run names a DIFFERENT incident with the same id.
                "current": row["boot"] == self.boot,
                "result": json.loads(row["result"]) if row["result"] else None}

    def recent_approvals(self) -> list[dict]:
        with self.database() as db:
            keys = db.execute("SELECT id FROM approvals ORDER BY rowid DESC LIMIT 50").fetchall()
        return [self.review(row["id"]) for row in keys]

    def decide(self, key: str, decision: str, _actor: str = "") -> dict:
        current = self.review(key)
        if current["status"] != "pending":
            return current
        # Waits like operation(): a dashboard refresh holds the lock briefly every
        # 2s, and refusing at once made approvals fail at random.
        if not self.lock.acquire(timeout=self.LOCK_WAIT_S):
            raise HTTPException(409, "Atandra is busy. Try again shortly.")
        submitted = False
        try:
            with self.database() as db:
                row = db.execute("SELECT * FROM approvals WHERE id=?", (key,)).fetchone()
                if row["status"] != "pending":
                    return self.review(key)
                args = json.loads(row["args"])
                if row["expires"] <= time.time():
                    status = "expired"
                elif decision == "reject":
                    status = "rejected"
                elif (row["boot"], row["revision"], row["project"]) != (
                    self.boot, self.revision, self.engine.project,
                ):
                    status = "stale"
                else:
                    try:
                        status = ("executing" if self.preview(row["operation"], args) ==
                                  json.loads(row["preview"]) else "stale")
                    except (HTTPException, OSError):
                        status = "stale"
                db.execute("UPDATE approvals SET status=?, decision=?, decided_at=?, decided_by=? WHERE id=?",
                           (status, decision, time.time(), _actor, key))
            if status != "executing":
                self.secrets.pop(key, None)
            if status == "executing":
                self.revision += 1
                self.executor.submit(self.execute, key, row["operation"], args, json.loads(row["preview"]))
                submitted = True
            return self.review(key)
        finally:
            if not submitted:
                self.lock.release()

    def execute(self, key: str, name: str, args: dict, preview: dict):
        try:
            try:
                if self.preview(name, args) != preview:
                    raise HTTPException(409, "The reviewed target changed")
                if name in SECRET_ACTIONS:
                    held = self.secrets.pop(key, ("", 0.0))[0]
                    if args.get("_credential") and not held:
                        raise HTTPException(409, "The secret was not kept (Atandra restarted). Add it again.")
                    result = self.actions[name](
                        **{k: v for k, v in args.items() if not k.startswith("_")}, _secret=held)
                elif name == "apply_fix":
                    result = self.apply_fix(**args, _proposal_digest=preview["proposal_digest"])
                else:
                    result = self.actions[name](**args)
                if name in {"live_brief", "reset"}:
                    result = {"ok": True}
                status = "failed" if isinstance(result, dict) and result.get("ok") is False else "succeeded"
            except ValidationError as exc:
                result, status = {"errors": self.validation_errors(exc)}, "failed"
            except HTTPException as exc:
                result, status = {"detail": exc.detail}, "failed"
            except Exception:
                import logging
                logging.exception("Atandra operation %s failed", name)
                result, status = {"detail": "The operation failed. Check the backend logs."}, "failed"
            with self.database() as db:
                db.execute("UPDATE approvals SET status=?, result=?, args=? WHERE id=?",
                           (status, json.dumps(result), "{}", key))
        finally:
            self.lock.release()

    @staticmethod
    def path(collection: dict[str, Path], name: str) -> Path:
        target = collection.get(name) if isinstance(name, str) else None
        if target is None or not target.exists() or target.resolve() != target:
            raise HTTPException(422, "Choose a configured source or repository")
        return target

    @staticmethod
    def port_identity(port: int) -> dict:
        if type(port) is not int or port in {
            int(os.getenv("ATANDRA_GATEWAY_PORT", "8200")),
            int(os.getenv("ATANDRA_AGENT_PORT", "8601")),
            int(os.getenv("LOG_AGENT_PORT", "3000")),
        }:
            raise HTTPException(422, "Choose a monitored service port")
        for item in discover_listening_ports():
            if item.get("port") == port:
                return {"port": port, "pid": item.get("pid")}
        raise HTTPException(422, "The port is no longer listening")

    def detach(self) -> dict:
        self._remember_watching("", "")
        self.runtime.detach_source()
        self.runtime.reset()
        self.engine.stream_provider("")
        self.engine.code_analysis = None
        self.engine.hypotheses = {}
        self.engine.outcomes = {}
        self.engine._spec = None
        return {"ok": True}

    def attach_source(self, source_id: str) -> dict:
        path = self.path(self.sources, source_id)
        self.detach()
        result = self.engine.attach(str(path), source_id)
        if result.get("ok"):
            self.runtime.attach_file(str(path))
            # Watching a file on its own makes it a project, named after the file.
            if not self.projects.get(source_id):
                self.projects.ensure(source_id)
                self.projects.add_source(source_id, "file", source_id)
            self._remember_watching("", "", source_id)
        return result

    def incident_assignment(self, project: str, incident_id: str, opened_at: str = "") -> dict | None:
        with self.database() as db:
            row = db.execute("SELECT * FROM incident_assignments WHERE project=? AND incident_id=? AND opened_at=?",
                             (project, incident_id, opened_at)).fetchone()
        return dict(row) if row else None

    def set_incident_assignment(self, project: str, incident_id: str, opened_at: str,
                                assignee_type: str | None, assignee_id: str | None, updated_by: str):
        with self.database() as db:
            if not assignee_type or not assignee_id:
                db.execute("DELETE FROM incident_assignments WHERE project=? AND incident_id=? AND opened_at=?",
                           (project, incident_id, opened_at))
                return None
            db.execute("""INSERT INTO incident_assignments(project,incident_id,opened_at,assignee_type,assignee_id,updated_by,updated_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(project,incident_id,opened_at) DO UPDATE SET
                assignee_type=excluded.assignee_type,assignee_id=excluded.assignee_id,
                updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
                       (project, incident_id, opened_at, assignee_type, assignee_id, updated_by, time.time()))
        return self.incident_assignment(project, incident_id, opened_at)

    def attach_port(self, port: int) -> dict:
        self.port_identity(port)
        self.detach()
        view = self.runtime.attach_port(port)
        source = view.get("source") or {}
        file_path = source.get("path")
        if source.get("type") == "file" and file_path and Path(file_path).is_file():
            self.engine.attach(file_path, f"port-{port}")
        return {"ok": True, "source": source}

    def combine(self, source_id: str, service: str = "") -> dict:
        result = self.engine.combine(str(self.path(self.sources, source_id)), service or source_id)
        project = self.projects.get(self.engine.project)
        if result.get("ok") and project is not None:
            # Kept with the project, so opening it again reads both files.
            try:
                self.projects.add_source(project["id"], "file", source_id)
            except ProjectError:
                pass
        return result

    def demo(self) -> dict:
        self.detach()
        self.runtime.start_demo()
        return {"ok": True}

    def ingest(self, line: str) -> dict:
        if len(line) > 65536:
            raise HTTPException(422, "Log line is too large")
        self.runtime.ingest_line(line, source="manual")
        return {"ok": True}

    def analyze(self, repo_id: str = "") -> dict:
        return self.engine.analyze_project(str(self.path(self.repos, repo_id)))

    def build_code_graph(self, repo_id: str = "") -> dict:
        if self.engine._analyzed_repo() != str(self.path(self.repos, repo_id)):
            raise HTTPException(409, "Analyze this repository first")
        return self.engine.build_code_graph()

    def suggest_purpose(self) -> dict:
        spec = self.engine.spec() if self.engine.pipeline else None
        if spec is None:
            return {"ok": False, "detail": "Not enough traces to derive a flow spec"}
        before = spec.to_dict()
        draft = FlowSpec.from_dict(before)
        detail = synthesize_critical(draft, self.engine.router, self.engine._project_brief())
        return {"ok": draft.to_dict() != before, "detail": detail,
                "before": before, "after": draft.to_dict()}

    def purpose_draft(self, draft_action_id: str) -> dict:
        row = self.review(draft_action_id)
        spec = self.engine.spec() if self.engine.pipeline else None
        if (row["operation"] != "mark_purpose" or row["status"] != "succeeded"
                or row["project"] != self.engine.project or spec is None
                or row["result"]["before"] != spec.to_dict()):
            raise HTTPException(409, "The flow spec changed or the draft is unavailable")
        return {key: row["result"][key] for key in ("before", "after")}

    def save_purpose(self, draft_action_id: str) -> dict:
        draft = FlowSpec.from_dict(self.purpose_draft(draft_action_id)["after"])
        with self.engine._lock:
            path = self.engine._spec_path()
            draft.name = path.stem
            draft.save(path.parent)
            self.engine._spec = draft
        return {"ok": True, "spec": draft.to_dict()}

    def draft_fix(self, incident_id: str, repo_id: str = "") -> dict:
        repo = str(self.path(self.repos, repo_id))
        # No code map (never analysed, or deleted with the project's data):
        # read the repo first instead of answering "Analyze this project
        # first" - the operator already said which repository to use.
        if self.engine._load_code() is None:
            analysed = self.engine.analyze_project(repo)
            if not analysed.get("ok"):
                return {"ok": False, "detail": "Could not analyze the repository first: "
                                               + str(analysed.get("detail", ""))}
        return self.engine.remediate(incident_id, repo)

    def patch_preview(self, incident_id: str, repo_id: str) -> dict:
        import subprocess
        repo = self.path(self.repos, repo_id)
        bundle = self.engine.proposal(incident_id)
        if not bundle.get("ok") or not bundle.get("patch"):
            raise HTTPException(422, "No proposed patch is available")
        if bundle.get("status") != "draft":
            raise HTTPException(422, "This patch was not proven, so it cannot be applied. "
                                     "Read it in the proposal and apply it by hand if it is right.")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                              capture_output=True, text=True, timeout=5)
        if head.returncode != 0:
            raise HTTPException(422, "Repository has no readable Git HEAD")
        patch = bundle["patch"]
        from atandra.l8_action.gate import AutonomyGate, changed_files
        verdict = AutonomyGate(tier="T2").validate_patch(patch, [])
        if not verdict.allowed:
            raise HTTPException(422, verdict.reason)
        files = changed_files(patch)
        identity = self.files_digest(repo, files)
        digest = hashlib.sha256(json.dumps([patch, bundle["reproducer"]]).encode()).hexdigest()
        return {"patch": patch, "proposal_digest": digest, "git_head": head.stdout.strip(),
                "file_fingerprint": identity}

    def apply_fix(self, incident_id: str, repo_id: str = "", run_tests: bool = False,
                  fast_only: bool = False, push_to: str = "", push_as: str = "", *,
                  _proposal_digest: str = "") -> dict:
        from atandra.l8_action import publish
        repo = self.path(self.repos, repo_id)
        git = publish.is_git_repo(repo)
        target = push_to.strip() or (publish.default_target(repo) if git else "")
        account = push_as.strip() or (publish.default_account(repo) if git else "")
        result = self.engine.apply_fix(
            incident_id, str(repo), run_tests=run_tests, fast_only=fast_only,
            expected_proposal_digest=_proposal_digest, backup_root=self.backups,
            push_to=target, push_as=account,
        )
        if push_to.strip():
            publish.save_target(repo, push_to.strip())   # shown pre-filled next time
        if push_as.strip():
            publish.save_account(repo, push_as.strip())
        if result.get("ok"):
            result["fingerprint"] = self.files_digest(repo, result["files"])
            result["backup_fingerprint"] = self.files_digest(Path(result["backup_path"]), result["files"])
        return result

    @staticmethod
    def files_digest(repo: Path, files: list[str]) -> str:
        digests = []
        for name in files:
            path = repo / name
            if (Path(name).is_absolute() or path.resolve() != path
                    or not path.is_relative_to(repo) or not path.is_file()):
                raise HTTPException(409, "Affected repository files changed")
            with path.open("rb") as handle:
                digest = hashlib.sha256()
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
            digests.append((name, digest.hexdigest()))
        return hashlib.sha256(json.dumps(digests).encode()).hexdigest()

    def restore_record(self, key: str) -> dict:
        record = self.review(key)
        result = record["result"] or {}
        if (record["operation"] != "apply_fix" or record["status"] != "succeeded"
                or record["project"] != self.engine.project or not result.get("backup_path")):
            raise HTTPException(422, "Choose an applied patch for the current project")
        args = record["review"]["parameters"]
        repo = self.path(self.repos, args["repo_id"])
        backup = Path(result["backup_path"])
        if (backup.parent != self.backups or backup.resolve() != backup or not backup.is_dir()
                or self.files_digest(repo, result["files"]) != result["fingerprint"]
                or self.files_digest(backup, result["files"]) != result["backup_fingerprint"]):
            raise HTTPException(409, "Backup or affected files changed")
        return {"repo_id": args["repo_id"], "incident_id": args["incident_id"],
                "files": result["files"], "fingerprint": result["fingerprint"]}

    def revert_fix(self, applied_action_id: str) -> dict:
        target = self.restore_record(applied_action_id)
        backup = self.review(applied_action_id)["result"]["backup_path"]
        return self.engine.revert_fix(target["incident_id"], str(self.path(self.repos, target["repo_id"])),
                                      backup, target["files"])

    # -- repositories ----------------------------------------------------------

    @property
    def repos(self) -> dict[str, Path]:
        """Every repository Atandra may read: environment ones, then dashboard ones."""
        return {**self.env_repos, **self.repo_store.paths()}

    def repository_details(self) -> list[dict]:
        rows = [{"name": name, "kind": "environment", "target": str(path),
                 "branch": "", "writable": True, "has_token": False, "present": path.is_dir()}
                for name, path in self.env_repos.items()]
        from atandra.l8_action import publish
        rows = rows + self.repo_store.list()
        for row in rows:
            path = self.repos.get(row.get("name"))
            if path is not None and publish.is_git_repo(path):
                row["push_to"] = publish.default_target(path)
                row["push_as"] = publish.default_account(path)
                row["push_accounts"] = publish.gh_accounts()
        return rows

    def require_writable(self, repo_id: str) -> None:
        if repo_id in self.env_repos:
            return
        if not self.repo_store.writable(repo_id):
            raise HTTPException(422, "This repository is read-only in Atandra. Apply the drafted"
                                     " patch yourself, or add the repository again with writing allowed.")

    def repo_preview(self, args: dict) -> dict:
        from atandra.repos import RepoError, git_dirty
        try:
            self.repo_store.check_name(args["name"], set(self.repos))
            chosen = self.repo_store.python(args["python"].strip())
            if args["kind"] == "local":
                if not args["path"].strip():
                    raise RepoError("Enter the folder's full path")
                folder = self.repo_store.local_folder(args["path"].strip())
                dirty = git_dirty(folder)
                return {"folder": str(folder), "writes": bool(args["writable"]),
                        "git": dirty is not None, "uncommitted_changes": bool(dirty),
                        "python": chosen or "found automatically"}
            if not args["url"].strip():
                raise RepoError("Enter the git URL")
            self.repo_store.remote(args["url"].strip(), args["branch"].strip())
            return {"clones_into": str(self.repo_store.clones / args["name"]),
                    "writes": bool(args["writable"]),
                    "python": chosen or "none yet: a clone has no virtualenv, set one in Settings",
                    "credential": "provided" if args.get("_credential") else "none"}
        except RepoError as exc:
            raise HTTPException(422, str(exc)) from None

    def repo_add(self, name: str, kind: Literal["local", "git"], path: str = "", url: str = "",
                 branch: str = "", python: str = "", writable: bool = False,
                 _secret: str = "") -> dict:
        """Add a repository from the dashboard. Read-only unless `writable`."""
        from atandra.repos import RepoError
        try:
            if kind == "local":
                result = self.repo_store.add_local(name, path.strip(), writable, python.strip())
            else:
                result = self.repo_store.add_git(name, url.strip(), branch.strip(), writable,
                                                 _secret, python.strip())
        except RepoError as exc:
            return {"ok": False, "detail": str(exc)}
        self._sync_interpreters()
        return result

    def repo_settings(self, name: str, python: str = "", writable: bool = False) -> dict:
        """Which Python runs this repository's code, and whether Apply may write."""
        from atandra.repos import RepoError
        try:
            result = self.repo_store.configure(name, python.strip(), writable)
        except RepoError as exc:
            return {"ok": False, "detail": str(exc)}
        self._sync_interpreters()
        return result

    def _sync_interpreters(self) -> None:
        from atandra.l8_action import runner
        runner.INTERPRETERS.clear()
        runner.INTERPRETERS.update(self.repo_store.interpreters())

    def repo_update(self, name: str) -> dict:
        from atandra.repos import RepoError
        try:
            return self.repo_store.update(name)
        except RepoError as exc:
            return {"ok": False, "detail": str(exc)}

    def repo_remove(self, name: str) -> dict:
        from atandra.repos import RepoError
        try:
            result = self.repo_store.remove(name)
        except RepoError as exc:
            return {"ok": False, "detail": str(exc)}
        self._sync_interpreters()
        return result

    def connector_add(self, name: str, kind: Literal["opik", "signoz", "mcp"], url: str = "",
                      workspace: str = "", project: str = "", service_names: str = "",
                      preset: str = "", command: str = "", logs_tool: str = "",
                      environment: str = "", secret_env: str = "", _secret: str = "") -> dict:
        """Register a connector from the dashboard. The secret arrives separately
        from the reviewed parameters and goes only into the connector store."""
        entry: dict = {"name": name, "kind": kind}
        if kind == "opik":
            from atandra.l1_ingestion.opik import parse_service_names
            entry.update(base_url=url, workspace=workspace, project=project,
                         service_names=parse_service_names(service_names), api_key=_secret)
        elif kind == "signoz":
            entry.update(base_url=url, api_key=_secret)
        else:
            import shlex
            from atandra.l1_ingestion.providers import MCP_PRESETS
            spec = MCP_PRESETS.get(preset) or {}
            env = parse_environment(environment)
            # A preset says where this server expects the form's fields:
            # opik-mcp reads the workspace from OPIK_WORKSPACE and takes the
            # project as a project_name argument on every call.
            if workspace and spec.get("workspace_env"):
                env.setdefault(spec["workspace_env"], workspace)
            secret_env = secret_env or spec.get("secret_env", "")
            if _secret:
                env[secret_env] = _secret
            arguments = None
            if project and spec.get("project_argument"):
                arguments = {**spec.get("arguments", {}), spec["project_argument"]: project}
            if spec.get("adapter") == "opik":
                from atandra.l1_ingestion.opik import parse_service_names
                entry["service_names"] = parse_service_names(service_names) or None
            entry.update(preset=preset, command=shlex.split(command) if command else None,
                         logs_tool=logs_tool, env=env or None, arguments=arguments,
                         secret_env=secret_env if _secret else "")
        return self.engine.add_provider(entry)

    def connector_preview(self, args: dict) -> dict:
        name, kind = args["name"], args["kind"]
        if not CONNECTOR_NAME.fullmatch(name):
            raise HTTPException(422, "Use a lowercase name of letters, digits, - or _ (it names the project)")
        url = args["url"].strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(422, "The URL must start with http:// or https://")
        extra: dict = {"credential": "provided" if args.get("_credential") else "none"}
        if kind == "signoz" and not url:
            raise HTTPException(422, "Enter the SigNoz URL")
        if kind == "mcp":
            import shlex
            from atandra.l1_ingestion.providers import MCP_PRESETS, McpClient
            preset = MCP_PRESETS.get(args["preset"]) if args["preset"] else None
            if args["preset"] and preset is None:
                raise HTTPException(422, "Unknown MCP preset")
            try:
                command = shlex.split(args["command"]) if args["command"] else list(
                    (preset or {}).get("command", []))
            except ValueError:
                raise HTTPException(422, "The command could not be parsed") from None
            if not command:
                raise HTTPException(422, "Enter the command that starts the MCP server")
            if not (args["logs_tool"] or (preset or {}).get("logs_tool")):
                raise HTTPException(422, "Enter the MCP tool that returns log records")
            secret_env = args["secret_env"] or (preset or {}).get("secret_env", "")
            if args.get("_credential") and not ENV_NAME.fullmatch(secret_env):
                raise HTTPException(422, "Name the environment variable the secret goes in, e.g. OPIK_API_KEY")
            parse_environment(args["environment"])
            # What will run on this server, exactly, is what the reviewer approves.
            extra["runs"] = command
            extra["installed"] = McpClient.resolve(command[0]) is not None
        if any(row["name"] == name for row in self.engine.providers()["providers"]):
            extra["replaces"] = name
        return extra

    def provider_add(self, profile_id: str) -> dict:
        # Profiles are operator configuration, never agent or browser inputs.
        profile = self.provider_profiles.get(profile_id)
        if not isinstance(profile, dict):
            raise HTTPException(422, "Choose a configured provider profile")
        return self.engine.add_provider(profile)

    def provider_stream(self, name: str = "", service: str = "", _project: str = "") -> dict:
        result = self.engine.stream_provider(name, service, **({"project": _project} if _project else {}))
        if result.get("ok"):
            self.engine.code_analysis = None
            self.engine.hypotheses = {}
            self.engine.outcomes = {}
            self.engine._spec = None
            if name and self.engine.project and not self.projects.get(self.engine.project):
                # Watching a connector on its own makes it a project, as before projects existed.
                self.projects.ensure(self.engine.project)
                self.projects.add_source(self.engine.project, "connector", name, self.engine.provider_service)
            self._remember_watching(name, service, self.engine.project if name else "")
        return result

    def _remember_watching(self, name: str, service: str, project: str = "") -> None:
        try:
            if name or project:
                write_text_atomic(self.watching_file, json.dumps({"name": name, "service": service, "project": project}))
            else:
                self.watching_file.unlink(missing_ok=True)
        except OSError:
            pass

    # -- projects --------------------------------------------------------------

    def project_repo(self) -> str:
        """The repository fixes and analysis use when none is named."""
        linked = self.projects.default_repo(self.engine.project)
        if linked in self.repos:
            return linked
        return next(iter(self.repos)) if len(self.repos) == 1 else ""

    def require_project(self, project_id: str) -> dict:
        try:
            return self.projects.require(project_id)
        except ProjectError as exc:
            raise HTTPException(422, str(exc)) from None

    def project_preview(self, name: str, args: dict) -> dict:
        """What the reviewer approves: the project as it is and what changes."""
        try:
            if name == "project_create":
                name_text = self.projects.check_name(args["name"])
                if args["source_id"]:
                    self.path(self.sources, args["source_id"])
                return {"name": name_text, "source": args["source_id"] or "none yet"}
            project = self.projects.require(args["project_id"])
            summary = {"project": project["name"], "sources": [self.source_label(row) for row in project["sources"]]}
            if name == "project_open":
                if not project["sources"]:
                    raise ProjectError("Add a source to this project first")
                for row in project["sources"]:
                    self.check_project_source(row["kind"], row["ref"])
                if self.engine.project and self.engine.project != project["id"]:
                    summary["stops_watching"] = self.engine.project
            elif name == "project_rename":
                summary["new_name"] = self.projects.check_name(args["name"])
            elif name == "project_source_add":
                ref, service = self.source_ref(args)
                self.check_project_source(args["kind"], ref)
                self.projects.check_source(project["id"], args["kind"], ref, service)
                summary["adds"] = self.source_label({"kind": args["kind"], "ref": ref, "service": service})
            elif name == "project_source_remove":
                ref, service = self.source_ref(args)
                if not any(row["kind"] == args["kind"] and row["ref"] == ref and row["service"] == service
                           for row in project["sources"]):
                    raise ProjectError("This source is not part of the project")
                summary["removes"] = self.source_label({"kind": args["kind"], "ref": ref, "service": service})
            elif name == "project_repo_link":
                self.path(self.repos, args["repo_id"])
                summary["links"] = args["repo_id"]
                summary["used_for_fixes"] = bool(args["default"]) or not project["repositories"]
            elif name == "project_repo_unlink":
                if not any(row["repo_id"] == args["repo_id"] for row in project["repositories"]):
                    raise ProjectError("This repository is not linked to the project")
                summary["unlinks"] = args["repo_id"]
            elif name == "project_remove":
                if args["project_id"] != args["confirm_name"]:
                    raise ProjectError("Confirm the exact project id")
                summary["keeps_data"] = "Stored analysis stays on disk. Use Delete project data to remove it."
            return summary
        except ProjectError as exc:
            raise HTTPException(422, str(exc)) from None

    @staticmethod
    def source_ref(args: dict) -> tuple[str, str]:
        if args["kind"] == "file":
            return args["source_id"], ""
        chosen = sorted({part.strip() for part in str(args["service"] or "").split(",") if part.strip()})
        return args["connector"], ",".join(chosen)

    @staticmethod
    def source_label(row: dict) -> str:
        if row["kind"] == "file":
            return f"log file {row['ref']}"
        return f"connector {row['ref']}" + (f" ({row['service']})" if row["service"] else " (every service)")

    def check_project_source(self, kind: str, ref: str) -> None:
        if kind == "file":
            self.path(self.sources, ref)
        elif not any(row["name"] == ref for row in self.engine.providers()["providers"]):
            raise HTTPException(422, f"Choose a configured connector ({ref} is not one)")

    def project_open(self, project_id: str) -> dict:
        """Watch every source of a project, in place of what is watched now."""
        project = self.require_project(project_id)
        sources = project["sources"]
        if not sources:
            return {"ok": False, "detail": "Add a source to this project first"}
        if sources[0]["kind"] == "connector":
            return self.provider_stream(sources[0]["ref"], sources[0]["service"], _project=project_id)
        paths = [self.path(self.sources, row["ref"]) for row in sources]
        self.detach()
        result = self.engine.attach(str(paths[0]), project_id)
        if not result.get("ok"):
            return result
        self.runtime.attach_file(str(paths[0]))
        combined = [self.engine.combine(str(path), row["ref"]) for path, row in zip(paths[1:], sources[1:])]
        self._remember_watching("", "", project_id)
        failed = [row.get("detail", "") for row in combined if not row.get("ok")]
        return {"ok": True, "project": project_id, "sources": len(sources),
                **({"warnings": failed} if failed else {})}

    def project_create(self, name: str, source_id: str = "") -> dict:
        try:
            project = self.projects.create(name)
            if source_id:
                self.path(self.sources, source_id)
                project = self.projects.add_source(project["id"], "file", source_id)
        except ProjectError as exc:
            return {"ok": False, "detail": str(exc)}
        return {"ok": True, "project": project}

    def project_rename(self, project_id: str, name: str) -> dict:
        try:
            return {"ok": True, "project": self.projects.rename(project_id, name)}
        except ProjectError as exc:
            return {"ok": False, "detail": str(exc)}

    def project_source_add(self, project_id: str, kind: Literal["file", "connector"], source_id: str = "",
                           connector: str = "", service: str = "") -> dict:
        ref, service = self.source_ref({"kind": kind, "source_id": source_id, "connector": connector, "service": service})
        self.check_project_source(kind, ref)
        try:
            project = self.projects.add_source(project_id, kind, ref, service)
        except ProjectError as exc:
            return {"ok": False, "detail": str(exc)}
        if project_id == self.engine.project and kind == "file":
            # The open project starts reading the new file now, not at the next open.
            self.engine.combine(str(self.path(self.sources, ref)), ref)
        return {"ok": True, "project": project}

    def project_source_remove(self, project_id: str, kind: Literal["file", "connector"], source_id: str = "",
                              connector: str = "", service: str = "") -> dict:
        ref, service = self.source_ref({"kind": kind, "source_id": source_id, "connector": connector, "service": service})
        try:
            project = self.projects.remove_source(project_id, kind, ref, service)
        except ProjectError as exc:
            return {"ok": False, "detail": str(exc)}
        detail = "Open the project again to stop reading it." if project_id == self.engine.project else ""
        return {"ok": True, "project": project, **({"detail": detail} if detail else {})}

    def project_repo_link(self, project_id: str, repo_id: str, default: bool = True) -> dict:
        self.path(self.repos, repo_id)
        try:
            return {"ok": True, "project": self.projects.link_repo(project_id, repo_id, default)}
        except ProjectError as exc:
            return {"ok": False, "detail": str(exc)}

    def project_repo_unlink(self, project_id: str, repo_id: str) -> dict:
        try:
            return {"ok": True, "project": self.projects.unlink_repo(project_id, repo_id)}
        except ProjectError as exc:
            return {"ok": False, "detail": str(exc)}

    def project_remove(self, project_id: str, confirm_name: str) -> dict:
        if project_id != confirm_name:
            raise HTTPException(422, "Confirm the exact project id")
        self.require_project(project_id)
        if project_id == self.engine.project:
            self.detach()
        self.projects.remove(project_id)
        return {"ok": True}

    def resume_watching(self) -> dict:
        """Start watching again what was being watched before a restart.

        Reaching the connector takes a network call, so the caller runs this
        off the startup path. A connector removed meanwhile is forgotten."""
        try:
            saved = json.loads(self.watching_file.read_text())
        except (OSError, ValueError):
            return {"ok": False, "detail": "nothing was being watched"}
        project = str(saved.get("project") or "")
        if project and self.projects.get(project):
            for _ in range(15):
                try:
                    with self.operation():
                        return self.project_open(project)
                except HTTPException as exc:
                    if exc.status_code != 409:
                        self._remember_watching("", "")
                        return {"ok": False, "detail": str(exc.detail)}
                    time.sleep(2)      # the dashboard is mid-request; try again
            return {"ok": False, "detail": "Atandra stayed busy; open the project again"}
        name = str(saved.get("name") or "")
        if not any(row["name"] == name for row in self.engine.providers()["providers"]):
            self._remember_watching("", "")
            return {"ok": False, "detail": f"connector {name} no longer exists"}
        for _ in range(15):
            try:
                with self.operation():
                    return self.provider_stream(name, str(saved.get("service") or ""))
            except HTTPException:
                time.sleep(2)          # the dashboard is mid-request; try again
        return {"ok": False, "detail": "Atandra stayed busy; watch the connector again"}

    def wipe_project(self, project: str, confirm_name: str) -> dict:
        if project != confirm_name:
            raise HTTPException(422, "Confirm the exact project name")
        if project == self.engine.project:
            self.detach()
        result = self.engine.wipe_project(project)
        if result.get("ok"):
            self.projects.remove(project)
        return result

    def state(self) -> dict:
        from atandra.canvas import suggested_questions
        engine = self.engine.state() if self.engine.pipeline else {"attached": False}
        if self.engine.pipeline:
            # The same step strips the case file draws, so the dashboard shows runs the same way.
            from atandra.canvas import Workspace, strip
            engine["run_strips"] = {run["trace_id"]: strip(run) for run in Workspace(engine).runs}
        providers = self.engine.providers()
        providers["providers"] = [
            {key: row[key] for key in ("name", "kind", "target", "has_key", "status")}
            for row in providers["providers"]
        ]
        return {"atandra": engine, "runtime": redact_runtime(self.runtime.wire_snapshot()),
                "projects": self.projects.list(),
                "project_repository": self.project_repo(),
                "sources": list(self.sources), "repositories": list(self.repos),
                "repository_details": self.repository_details(),
                "providers": providers,
                "provider_profiles": list(self.provider_profiles),
                "suggestions": suggested_questions(engine, list(self.sources), providers["providers"]),
                "actions": self.action_schemas,
                "queries": sorted(self.reads)}

    def overview(self) -> dict:
        state = self.engine.state() if self.engine.pipeline else {"attached": False}
        return {name: state.get(name) for name in ("attached", "project", "funnel", "model")}

    def incidents(self) -> list:
        return self.engine.state().get("incidents", [])[-20:] if self.engine.pipeline else []

    def retained_incidents(self) -> list:
        """Every incident the engine still holds, not only the newest shown to chat."""
        return self.engine.state().get("incidents", []) if self.engine.pipeline else []

    def incident(self, incident_id: str) -> dict:
        return next((i for i in self.incidents() if i["id"] == incident_id),
                    {"ok": False, "detail": "Incident not found"})

    def _mcp_read(self, name: str, **args):
        if self.engine.pipeline is None:
            return {"ok": False, "detail": "Attach a source first"}
        result = AtandraMcp(self.engine).handle(
            {"id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        return json.loads(result["result"]["content"][0]["text"])

    def run(self, run_id: str):
        return self._mcp_read("get_run", run_id=run_id)

    def block(self, kind: str, target: str) -> dict:
        from atandra.canvas import block
        return block(self.engine, kind, target)

    def history(self, query: str):
        return self._mcp_read("query_incident_history", query=query)

    def audit(self, window: str = "24h"):
        return self.runtime.audit_report(window)

    def audit_html(self, window: str):
        report = self.runtime.audit_report_object(window)
        return render_html(AuditReport(**redact_runtime(report.as_dict())),
                           redact(self.runtime.source_label()))
