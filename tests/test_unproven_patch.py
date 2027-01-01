"""A patch Atandra could not prove is kept for a human to read, never applied.

The fix agent saves the diff of a BLOCKED proposal too (the gate rejected it,
it hid the error, or the reproducer still failed). Applying used to check only
that a fix.patch existed, so one click wrote an unproven patch into the repo."""

import subprocess

import pytest

from atandra.server import proposal_status

PATCH = """--- a/app.py
+++ b/app.py
@@ -1 +1 @@
-value = 1
+value = 2
"""


def test_the_status_line_is_read_as_one_word():
    assert proposal_status("# p\n\nSTATUS: DRAFT - requires human review and application\n") == "draft"
    assert proposal_status("STATUS: BLOCKED\n\nDETAIL: gate rejected the patch") == "blocked"
    assert proposal_status("STATUS: ADVISE\n") == "advise"
    assert proposal_status("no status line at all") == ""


@pytest.fixture
def engine(tmp_path, monkeypatch):
    from atandra import server
    monkeypatch.setattr(server, "ATANDRA_HOME", tmp_path / "home")
    app = server.AtandraApp()
    app._stop.set()
    app._thread.join(timeout=2)
    app.project = "svc"
    yield app
    app.close()


def bundle(engine, tmp_path, status: str):
    from atandra import server
    folder = server.ATANDRA_HOME / "projects" / "svc" / "proposals" / "INC-1"
    folder.mkdir(parents=True)
    (folder / "PROPOSAL.md").write_text(f"# [atandra] proposal for INC-1\n\nSTATUS: {status}\n")
    (folder / "fix.patch").write_text(PATCH)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("value = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    return repo


@pytest.mark.parametrize("status", ["BLOCKED", "ADVISE", "STOPPED"])
def test_an_unproven_patch_is_refused_and_the_repo_is_untouched(engine, tmp_path, status):
    repo = bundle(engine, tmp_path, status)
    assert engine.proposal("INC-1")["status"] == status.lower()
    result = engine.apply_fix("INC-1", str(repo), run_tests=False)
    assert result["ok"] is False and "not proven" in result["detail"]
    assert (repo / "app.py").read_text() == "value = 1\n"


def test_a_proposal_without_a_status_is_not_applied_either(engine, tmp_path):
    from atandra import server
    repo = bundle(engine, tmp_path, "")
    (server.ATANDRA_HOME / "projects" / "svc" / "proposals" / "INC-1" / "PROPOSAL.md").write_text("# old\n")
    result = engine.apply_fix("INC-1", str(repo), run_tests=False)
    assert result["ok"] is False
    assert (repo / "app.py").read_text() == "value = 1\n"


def test_the_review_refuses_an_unproven_patch_before_anyone_is_asked(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from atandra.agent_actions import LocalOperations

    class Engine:
        def proposal(self, incident_id):
            return {"ok": True, "patch": PATCH, "reproducer": "", "status": "blocked"}

    ops = LocalOperations.__new__(LocalOperations)
    ops.engine = Engine()
    ops.env_repos = {"repo": tmp_path}
    monkeypatch.setattr(LocalOperations, "repos", property(lambda self: self.env_repos))
    with pytest.raises(HTTPException) as refused:
        ops.patch_preview("INC-1", "repo")
    assert refused.value.status_code == 422 and "not proven" in refused.value.detail


def test_a_proven_draft_is_still_applied(engine, tmp_path, monkeypatch):
    from atandra.l8_action import publish
    monkeypatch.setattr(publish, "enabled", lambda: False)     # no fix branch, no push
    repo = bundle(engine, tmp_path, "DRAFT - requires human review and application")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "."], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "start"], cwd=repo, check=True)
    result = engine.apply_fix("INC-1", str(repo), run_tests=False, backup_root=tmp_path / "backups")
    assert result["ok"] is True, result
    assert (repo / "app.py").read_text() == "value = 2\n"
