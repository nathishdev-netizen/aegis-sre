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
from typing import get_type_hints

from fastapi import HTTPException
from pydantic import ConfigDict, ValidationError, create_model, validate_call

from aegis.l3_storage.store import AEGIS_HOME
from aegis.l2_normalization.redactor import redact
from aegis.l4_understanding.flowspec import FlowSpec, synthesize_critical
from aegis.mcp_server import AegisMcp
from aegis.server import AegisApp
from app.core.audit import AuditReport, render_html
from app.core.discovery import discover_listening_ports
from app.core.state import RuntimeState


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
    def __init__(self, engine: AegisApp, sources: dict[str, Path],
                 repos: dict[str, Path], directory: Path):
        self.engine = engine
        self.runtime = RuntimeState(state_dir=directory, sanitize_line=redact)
        self.runtime.dev_mode = False
        self.sources = sources
        self.repos = repos
        self.provider_profiles = json.loads(os.environ.get("AEGIS_AGENT_PROVIDER_PROFILES", "{}"))
        if not isinstance(self.provider_profiles, dict):
            raise ValueError("AEGIS_AGENT_PROVIDER_PROFILES must be a JSON object")
        self.lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-action")
        self.revision = 0
        self.boot = uuid.uuid4().hex
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lease = (directory / "worker.lock").open("a")
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lease.close()
            raise RuntimeError("An Aegis integration worker already owns this state directory") from None
        self.db = directory / "operations.db"
        self.backups = (directory / "backups").resolve()
        with self.database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY, operation TEXT NOT NULL, args TEXT NOT NULL,
                preview TEXT NOT NULL, project TEXT NOT NULL, boot TEXT NOT NULL,
                revision INTEGER NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL,
                decision TEXT, decided_at REAL, result TEXT
            )""")
            db.execute("UPDATE approvals SET status='stale' WHERE status='pending'")
            db.execute("UPDATE approvals SET status='interrupted' WHERE status='executing'")
        self.reads = {
            "overview": self.overview, "incidents": self.incidents,
            "incident": self.incident, "run": self.run, "history": self.history,
            "ask": self.runtime.answer_query, "explain": engine.explain,
            "investigate": engine.investigate, "simulate": engine.simulate,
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
            "provider_add": self.provider_add, "provider_check": engine.check_provider,
            "provider_services": engine.provider_services,
            "provider_stream": self.provider_stream, "provider_remove": engine.remove_provider,
            "wipe_project": self.wipe_project,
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

    @contextmanager
    def operation(self):
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "Aegis is busy. Try again shortly.")
        try:
            yield
        finally:
            self.lock.release()

    def close(self):
        self.executor.shutdown(wait=True)
        self.runtime.reset()
        self.lease.close()

    def read(self, name: str, args: dict):
        method = self.reads.get(name)
        if method is None:
            raise HTTPException(404, "Unknown query")
        with self.operation():
            try:
                result = method(**args)
                return redact_runtime(result) if name in {"ask", "audit"} else result
            except ValidationError as exc:
                raise HTTPException(422, self.validation_errors(exc)) from None

    @staticmethod
    def validation_errors(exc: ValidationError):
        return [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]}
                for e in exc.errors(include_input=False, include_url=False)]

    def prepare(self, name: str, args: dict) -> dict:
        if name not in self.actions:
            raise HTTPException(404, "Unknown action")
        # The operator supplies only public parameters. File paths, patches,
        # provider credentials and restore records are resolved by this service.
        with self.operation():
            try:
                args = self.forms[name].model_validate(args).model_dump()
            except ValidationError as exc:
                raise HTTPException(422, self.validation_errors(exc)) from None
            if name == "ingest":
                if len(args["line"]) > 65536:
                    raise HTTPException(422, "Log line is too large")
                args["line"] = redact(args["line"])
            preview = self.preview(name, args)
            key = uuid.uuid4().hex
            with self.database() as db:
                count = db.execute(
                    "SELECT count(*) FROM approvals WHERE status='pending' AND expires>?",
                    (time.time(),),
                ).fetchone()[0]
                if count >= 128:
                    raise HTTPException(429, "Too many pending approvals")
                db.execute("""INSERT INTO approvals
                    (id,operation,args,preview,project,boot,revision,expires,status)
                    VALUES (?,?,?,?,?,?,?,?,'pending')""",
                    (key, name, json.dumps(args), json.dumps(preview), self.engine.project,
                     self.boot, self.revision, time.time() + 300))
            return self.review(key)

    def preview(self, name: str, args: dict) -> dict:
        if "incident_id" in args and not re.fullmatch(r"[\w-]{1,100}", args["incident_id"], re.ASCII):
            raise HTTPException(422, "Invalid incident ID")
        if name == "attach_source" or name == "combine":
            self.path(self.sources, args.get("source_id"))
        if name in {"analyze", "draft_fix", "apply_fix", "build_code_graph"}:
            self.path(self.repos, args.get("repo_id"))
        extra = {}
        if name == "attach_port":
            extra["port_identity"] = self.port_identity(args["port"])
        if name == "provider_stream":
            for value in (args["name"], args["service"]):
                if value in {".", ".."} or any(part in value for part in ("/", "\\", "\x00")):
                    raise HTTPException(422, "Invalid provider or service name")
        if name == "apply_fix":
            extra.update(self.patch_preview(args["incident_id"], args["repo_id"]))
        if name == "revert_fix":
            extra.update(self.restore_record(args["applied_action_id"]))
        if name == "save_purpose":
            extra.update(self.purpose_draft(args["draft_action_id"]))
        if name == "wipe_project":
            if args["project"] != args["confirm_name"]:
                raise HTTPException(422, "Confirm the exact project name")
            root = (AEGIS_HOME / "projects").resolve()
            path = root / args["project"]
            if not path.is_dir() or path.resolve() != path or path.parent != root:
                raise HTTPException(422, "Choose an existing project")
            st = path.stat()
            extra["directory_identity"] = [st.st_dev, st.st_ino]
        return {"parameters": args, **extra}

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
                "result": json.loads(row["result"]) if row["result"] else None}

    def recent_approvals(self) -> list[dict]:
        with self.database() as db:
            keys = db.execute("SELECT id FROM approvals ORDER BY rowid DESC LIMIT 50").fetchall()
        return [self.review(row["id"]) for row in keys]

    def decide(self, key: str, decision: str) -> dict:
        current = self.review(key)
        if current["status"] != "pending":
            return current
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "Aegis is busy. Try again shortly.")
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
                db.execute("UPDATE approvals SET status=?, decision=?, decided_at=? WHERE id=?",
                           (status, decision, time.time(), key))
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
                result = (self.apply_fix(**args, _proposal_digest=preview["proposal_digest"])
                          if name == "apply_fix" else self.actions[name](**args))
                if name in {"live_brief", "reset"}:
                    result = {"ok": True}
                status = "failed" if isinstance(result, dict) and result.get("ok") is False else "succeeded"
            except ValidationError as exc:
                result, status = {"errors": self.validation_errors(exc)}, "failed"
            except HTTPException as exc:
                result, status = {"detail": exc.detail}, "failed"
            except Exception:
                import logging
                logging.exception("Aegis operation %s failed", name)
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
            int(os.getenv("AEGIS_GATEWAY_PORT", "8200")),
            int(os.getenv("AEGIS_AGENT_PORT", "8601")),
            int(os.getenv("LOG_AGENT_PORT", "3000")),
        }:
            raise HTTPException(422, "Choose a monitored service port")
        for item in discover_listening_ports():
            if item.get("port") == port:
                return {"port": port, "pid": item.get("pid")}
        raise HTTPException(422, "The port is no longer listening")

    def detach(self) -> dict:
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
        return result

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
        return self.engine.combine(str(self.path(self.sources, source_id)), service or source_id)

    def demo(self) -> dict:
        self.detach()
        self.runtime.start_demo()
        return {"ok": True}

    def ingest(self, line: str) -> dict:
        if len(line) > 65536:
            raise HTTPException(422, "Log line is too large")
        self.runtime.ingest_line(line, source="manual")
        return {"ok": True}

    def analyze(self, repo_id: str) -> dict:
        return self.engine.analyze_project(str(self.path(self.repos, repo_id)))

    def build_code_graph(self, repo_id: str) -> dict:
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

    def draft_fix(self, incident_id: str, repo_id: str) -> dict:
        return self.engine.remediate(incident_id, str(self.path(self.repos, repo_id)))

    def patch_preview(self, incident_id: str, repo_id: str) -> dict:
        import subprocess
        repo = self.path(self.repos, repo_id)
        bundle = self.engine.proposal(incident_id)
        if not bundle.get("ok") or not bundle.get("patch"):
            raise HTTPException(422, "No proposed patch is available")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                              capture_output=True, text=True, timeout=5)
        if head.returncode != 0:
            raise HTTPException(422, "Repository has no readable Git HEAD")
        patch = bundle["patch"]
        from aegis.l8_action.gate import AutonomyGate, changed_files
        verdict = AutonomyGate(tier="T2").validate_patch(patch, [])
        if not verdict.allowed:
            raise HTTPException(422, verdict.reason)
        files = changed_files(patch)
        identity = self.files_digest(repo, files)
        digest = hashlib.sha256(json.dumps([patch, bundle["reproducer"]]).encode()).hexdigest()
        return {"patch": patch, "proposal_digest": digest, "git_head": head.stdout.strip(),
                "file_fingerprint": identity}

    def apply_fix(self, incident_id: str, repo_id: str, run_tests: bool = False,
                  fast_only: bool = False, *, _proposal_digest: str = "") -> dict:
        repo = self.path(self.repos, repo_id)
        result = self.engine.apply_fix(
            incident_id, str(repo), run_tests=run_tests, fast_only=fast_only,
            expected_proposal_digest=_proposal_digest, backup_root=self.backups,
        )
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

    def provider_add(self, profile_id: str) -> dict:
        # Profiles are operator configuration, never agent or browser inputs.
        profile = self.provider_profiles.get(profile_id)
        if not isinstance(profile, dict):
            raise HTTPException(422, "Choose a configured provider profile")
        return self.engine.add_provider(profile)

    def provider_stream(self, name: str = "", service: str = "") -> dict:
        result = self.engine.stream_provider(name, service)
        if result.get("ok"):
            self.runtime.reset()
            self.engine.code_analysis = None
            self.engine.hypotheses = {}
            self.engine.outcomes = {}
            self.engine._spec = None
        return result

    def wipe_project(self, project: str, confirm_name: str) -> dict:
        if project != confirm_name:
            raise HTTPException(422, "Confirm the exact project name")
        if project == self.engine.project:
            self.detach()
        return self.engine.wipe_project(project)

    def state(self) -> dict:
        engine = self.engine.state() if self.engine.pipeline else {"attached": False}
        if self.engine.pipeline:
            # The same step strips the case file draws, so the dashboard shows runs the same way.
            from aegis.canvas import Workspace, strip
            engine["run_strips"] = {run["trace_id"]: strip(run) for run in Workspace(engine).runs}
        providers = self.engine.providers()
        providers["providers"] = [
            {key: row[key] for key in ("name", "kind", "has_key", "status")}
            for row in providers["providers"]
        ]
        return {"aegis": engine, "runtime": redact_runtime(self.runtime.wire_snapshot()),
                "sources": list(self.sources), "repositories": list(self.repos),
                "providers": providers,
                "provider_profiles": list(self.provider_profiles),
                "actions": self.action_schemas,
                "queries": sorted(self.reads)}

    def overview(self) -> dict:
        state = self.engine.state() if self.engine.pipeline else {"attached": False}
        return {name: state.get(name) for name in ("attached", "project", "funnel", "model")}

    def incidents(self) -> list:
        return self.engine.state().get("incidents", [])[-20:] if self.engine.pipeline else []

    def incident(self, incident_id: str) -> dict:
        return next((i for i in self.incidents() if i["id"] == incident_id),
                    {"ok": False, "detail": "Incident not found"})

    def _mcp_read(self, name: str, **args):
        if self.engine.pipeline is None:
            return {"ok": False, "detail": "Attach a source first"}
        result = AegisMcp(self.engine).handle(
            {"id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        return json.loads(result["result"]["content"][0]["text"])

    def run(self, run_id: str):
        return self._mcp_read("get_run", run_id=run_id)

    def block(self, kind: str, target: str) -> dict:
        from aegis.canvas import block
        return block(self.engine, kind, target)

    def history(self, query: str):
        return self._mcp_read("query_incident_history", query=query)

    def audit(self, window: str = "24h"):
        return self.runtime.audit_report(window)

    def audit_html(self, window: str):
        report = self.runtime.audit_report_object(window)
        return render_html(AuditReport(**redact_runtime(report.as_dict())),
                           redact(self.runtime.source_label()))
