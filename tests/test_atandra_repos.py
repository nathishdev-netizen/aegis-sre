"""Repositories added from the dashboard: a local folder or a git URL.

Everything lives in temporary directories; git runs against a local bare
repository (file://), so there is no network.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from atandra import repos as repos_module  # noqa: E402
from atandra.repos import RepoRegistry  # noqa: E402


def git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
                        "HOME": str(cwd or ".")})


@pytest.fixture
def remote(tmp_path):
    """A bare repository with one commit on main, and a working copy to push from."""
    bare, work = tmp_path / "remote.git", tmp_path / "work"
    git("init", "--bare", "-b", "main", str(bare))
    git("clone", str(bare), str(work))
    (work / "app.py").write_text("print('v1')\n")
    git("add", ".", cwd=work)
    git("commit", "-m", "v1", cwd=work)
    git("push", "origin", "HEAD:main", cwd=work)
    return bare, work


@pytest.fixture
def operations(tmp_path):
    from atandra.agent_actions import LocalOperations
    from atandra.l1_ingestion.providers import ProviderRegistry
    from atandra.server import AtandraApp
    engine = AtandraApp()
    engine._stop.set()
    engine.registry = ProviderRegistry(tmp_path / "providers.json")
    ops = LocalOperations(engine, {}, {"from-env": tmp_path}, tmp_path / "state")
    ops.repo_store = RepoRegistry(tmp_path / "atandra")
    yield ops
    ops.close()
    engine.close()


def settle(ops, key):
    for _ in range(200):
        record = ops.review(key)
        if record["status"] not in {"pending", "executing"}:
            return record
        time.sleep(0.02)
    raise AssertionError("the action did not finish")


def run(ops, action, form):
    pending = ops.prepare(action, form)
    ops.decide(pending["id"], "approve")
    return pending, settle(ops, pending["id"])


def test_a_local_folder_is_used_in_place_and_read_only_by_default(operations, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    pending, done = run(operations, "repo_add", {"name": "paideia", "kind": "local",
                                                 "path": str(project)})
    assert pending["review"]["folder"] == str(project.resolve())
    assert pending["review"]["writes"] is False
    assert done["status"] == "succeeded"
    assert operations.repos["paideia"] == project.resolve()
    state = operations.state()
    assert "paideia" in state["repositories"]
    row = next(r for r in state["repository_details"] if r["name"] == "paideia")
    assert row["kind"] == "local" and row["writable"] is False


def test_the_review_warns_about_uncommitted_changes(operations, remote):
    _, work = remote
    (work / "app.py").write_text("print('edited')\n")
    pending = operations.prepare("repo_add", {"name": "w", "kind": "local", "path": str(work)})
    assert pending["review"]["git"] is True and pending["review"]["uncommitted_changes"] is True


def test_a_git_url_is_cloned_into_atandra_own_folder_updated_and_removed(operations, remote):
    bare, work = remote
    _, done = run(operations, "repo_add", {"name": "svc", "kind": "git",
                                           "url": f"file://{bare}", "branch": "main"})
    assert done["status"] == "succeeded"
    clone = operations.repo_store.clones / "svc"
    assert (clone / "app.py").read_text() == "print('v1')\n"
    # A new commit upstream reaches the clone on Update.
    (work / "app.py").write_text("print('v2')\n")
    git("commit", "-am", "v2", cwd=work)
    git("push", "origin", "HEAD:main", cwd=work)
    _, updated = run(operations, "repo_update", {"name": "svc"})
    assert updated["status"] == "succeeded" and (clone / "app.py").read_text() == "print('v2')\n"
    # Remove deletes Atandra's own copy...
    _, removed = run(operations, "repo_remove", {"name": "svc"})
    assert removed["result"]["deleted_copy"] is True and not clone.exists()


def test_removing_a_local_folder_never_deletes_it(operations, tmp_path):
    project = tmp_path / "mine"
    project.mkdir()
    (project / "keep.txt").write_text("x")
    run(operations, "repo_add", {"name": "mine", "kind": "local", "path": str(project)})
    _, removed = run(operations, "repo_remove", {"name": "mine"})
    assert removed["result"]["deleted_copy"] is False and (project / "keep.txt").exists()


def test_an_access_token_goes_to_git_only_through_its_environment(operations, monkeypatch, tmp_path):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs.get("env") or {}))
        Path(command[-1]).mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(repos_module.subprocess, "run", fake_run)
    pending, done = run(operations, "repo_add", {"name": "private", "kind": "git",
                                                 "url": "https://example.com/org/private.git",
                                                 "secret": "ghp_supersecret"})
    assert done["status"] == "succeeded"
    assert pending["review"]["credential"] == "provided"
    command, env = calls[0]
    assert "ghp_supersecret" not in " ".join(command)
    assert any(key.startswith("GIT_CONFIG_VALUE") for key in env)
    with operations.database() as db:
        assert "ghp_supersecret" not in json.dumps([dict(r) for r in db.execute("SELECT * FROM approvals")])
    assert "ghp_supersecret" not in json.dumps(operations.state())
    assert operations.state()["repository_details"][-1]["has_token"] is True


def test_apply_is_refused_on_a_read_only_repository(operations, tmp_path):
    from fastapi import HTTPException
    project = tmp_path / "ro"
    project.mkdir()
    run(operations, "repo_add", {"name": "ro", "kind": "local", "path": str(project)})
    with pytest.raises(HTTPException, match="read-only"):
        operations.prepare("apply_fix", {"incident_id": "INC-1", "repo_id": "ro"})


@pytest.mark.parametrize("form, message", [
    ({"name": "x", "kind": "local", "path": "relative/path"}, "full path"),
    ({"name": "x", "kind": "local", "path": "/no/such/folder/anywhere"}, "No folder"),
    ({"name": "x", "kind": "git", "url": "ftp://host/repo"}, "git URL"),
    ({"name": "Bad Name", "kind": "local", "path": "/tmp"}, "lowercase"),
    ({"name": "from-env", "kind": "local", "path": "/tmp"}, "already exists"),
])
def test_bad_repository_forms_are_refused_before_review(operations, form, message):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as refused:
        operations.prepare("repo_add", form)
    assert message in str(refused.value.detail)


def test_environment_repositories_still_work_and_cannot_be_removed_here(operations):
    from fastapi import HTTPException
    assert "from-env" in operations.repos
    with pytest.raises(HTTPException, match="environment"):
        operations.prepare("repo_remove", {"name": "from-env"})


def fake_venv(root: Path) -> Path:
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "python").symlink_to(sys.executable)
    return root


def test_a_clone_can_be_given_the_python_that_runs_its_code(operations, remote, tmp_path):
    """A git clone carries no virtualenv, so the reproducer ran under a bare
    python3 that could not import fastapi - with a working venv on disk."""
    from atandra.l8_action import runner
    bare, _ = remote
    run(operations, "repo_add", {"name": "svc", "kind": "git", "url": f"file://{bare}"})
    clone = operations.repo_store.clones / "svc"
    assert runner._interpreter_for(clone) == "python3"          # nothing in a clone
    venv = fake_venv(tmp_path / "project-venv")
    pending, done = run(operations, "repo_settings", {"name": "svc", "python": str(venv),
                                                      "writable": True})
    assert done["status"] == "succeeded"
    assert pending["review"]["python"] == str(venv / "bin" / "python")
    assert runner._interpreter_for(clone) == str(venv / "bin" / "python")
    row = next(r for r in operations.state()["repository_details"] if r["name"] == "svc")
    assert row["python"].endswith("bin/python") and row["writable"] is True
    # Apply is now allowed past the read-only check (it fails later, for want of an incident).
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as refused:
        operations.prepare("apply_fix", {"incident_id": "INC-1", "repo_id": "svc"})
    assert "read-only" not in str(refused.value.detail)
    runner.INTERPRETERS.clear()


def test_a_python_that_does_not_exist_is_refused_before_review(operations, tmp_path):
    from fastapi import HTTPException
    project = tmp_path / "p"
    project.mkdir()
    with pytest.raises(HTTPException, match="No Python"):
        operations.prepare("repo_add", {"name": "p", "kind": "local", "path": str(project),
                                        "python": str(tmp_path / "nowhere")})
