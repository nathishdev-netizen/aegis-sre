"""Approved fixes are committed on one branch in a separate worktree and pushed.

A local bare repository stands in for the remote; no network.
"""

import subprocess
from pathlib import Path

import pytest

from aegis.l8_action import publish
from aegis.l8_action.apply import PatchApplier

GOOD = "def classify(x):\n    return x.upper()\n"
BROKEN = "def classify(x):\n    return x.missing_attribute\n"
FIX = """--- a/app.py
+++ b/app.py
@@ -1,2 +1,2 @@
 def classify(x):
-    return x.missing_attribute
+    return x.upper()
"""


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_DATA_DIR", str(tmp_path / "aegis"))
    monkeypatch.delenv("AEGIS_FIX_BRANCH", raising=False)
    monkeypatch.delenv("AEGIS_FIX_REMOTE", raising=False)
    monkeypatch.delenv("AEGIS_PUBLISH_FIXES", raising=False)
    monkeypatch.delenv("AEGIS_PUSH_FIXES", raising=False)
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    repo = tmp_path / "service"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "dev@example.test")
    git(repo, "config", "user.name", "Dev")
    (repo / "app.py").write_text(GOOD)
    (repo / "notes.py").write_text("x = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "start")
    git(repo, "remote", "add", "team", str(remote))
    git(repo, "push", "-u", "team", "main")
    return repo, remote


def drill_break(repo):
    """What the drill does: commit the break on the fix branch, and put the same
    broken file in the running checkout as an uncommitted edit."""
    tree = publish.ensure_worktree(repo, publish.branch_name(), "team")
    (tree / "app.py").write_text(BROKEN)
    git(tree, "commit", "-am", "drill: break classify")
    (repo / "app.py").write_text(BROKEN)
    return tree


def test_approved_fix_is_applied_live_then_committed_and_pushed(checkout):
    repo, remote = checkout
    (repo / "notes.py").write_text("x = 2  # the developer's own unfinished work\n")
    drill_break(repo)
    recorded = publish.recorded_on_branch(repo, ["app.py"])
    assert recorded == {"app.py"}
    applied = PatchApplier(repo).apply(FIX, run_tests=False, recorded=recorded)
    assert applied.applied, applied.detail
    assert (repo / "app.py").read_text() == GOOD          # live code fixed

    result = publish.publish(repo, FIX, "fix(INC-7): restore classify")
    assert result["ok"] and result["pushed"], result
    assert result["branch"] == "aegis-atandra-changes" and result["remote"] == "team"
    log = git(remote, "log", "--format=%s", "aegis-atandra-changes")
    assert log.splitlines() == ["fix(INC-7): restore classify", "drill: break classify", "start"]
    assert git(remote, "show", "aegis-atandra-changes:app.py") + "\n" == GOOD
    # The developer's checkout: same branch, nothing staged or committed, their edit intact.
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert git(repo, "log", "--format=%s") == "start"
    assert "x = 2" in (repo / "notes.py").read_text()
    assert git(repo, "diff", "--cached") == ""


def test_unrecorded_edits_in_the_fixed_file_still_block_apply(checkout):
    repo, _ = checkout
    (repo / "app.py").write_text(BROKEN)                  # nobody committed this anywhere
    applied = PatchApplier(repo).apply(FIX, run_tests=False,
                                       recorded=publish.recorded_on_branch(repo, ["app.py"]))
    assert not applied.applied and "uncommitted edits (app.py)" in applied.detail


def test_edits_in_other_files_do_not_block_apply(checkout):
    repo, _ = checkout
    git(repo, "commit", "-qm", "bug lands", "--allow-empty")
    (repo / "app.py").write_text(BROKEN)
    git(repo, "commit", "-qam", "the bug is committed")
    (repo / "notes.py").write_text("x = 3\n")              # unrelated open work
    applied = PatchApplier(repo).apply(FIX, run_tests=False)
    assert applied.applied, applied.detail


def test_a_fix_the_branch_cannot_take_is_refused_not_forced(checkout):
    repo, _ = checkout
    publish.ensure_worktree(repo, publish.branch_name(), "team")   # branch has the GOOD code
    result = publish.publish(repo, FIX, "fix: x")
    assert not result["ok"] and "does not apply" in result["detail"]


ZERO_CONTEXT = """--- a/app.py
+++ b/app.py
@@ -2 +2 @@
-    return x.missing_attribute
+    return x.upper()
"""


def test_a_patch_with_no_context_lines_is_still_committed(checkout):
    """The INC-5 drill: the model wrote "@@ -62 +62 @@" with only the -/+ pair.
    The live apply took it, but plain `git apply` rejected it on the branch, so
    the fix ran live and was never committed or pushed."""
    repo, remote = checkout
    drill_break(repo)
    result = publish.publish(repo, ZERO_CONTEXT, "fix: zero context")
    assert result["ok"] and result["pushed"], result
    assert git(remote, "show", "aegis-atandra-changes:app.py") + "\n" == GOOD


def test_a_zero_context_patch_against_the_wrong_base_is_still_refused(checkout):
    repo, _ = checkout
    publish.ensure_worktree(repo, publish.branch_name(), "team")   # already GOOD
    result = publish.publish(repo, ZERO_CONTEXT, "fix: x")
    assert not result["ok"] and "does not apply" in result["detail"]


def test_push_can_be_turned_off(checkout, monkeypatch):
    repo, remote = checkout
    monkeypatch.setenv("AEGIS_PUSH_FIXES", "false")
    drill_break(repo)
    result = publish.publish(repo, FIX, "fix: x")
    assert result["ok"] and not result["pushed"]
    assert subprocess.run(["git", "rev-parse", "--verify", "aegis-atandra-changes"], cwd=remote,
                          capture_output=True).returncode != 0


def test_unsafe_branch_names_are_rejected(monkeypatch):
    monkeypatch.setenv("AEGIS_FIX_BRANCH", "../main")
    with pytest.raises(ValueError):
        publish.branch_name()


def test_opik_span_errors_carry_the_project_frame_to_the_code_mapper():
    """A failure seen only through Opik must still point at file:line, or the fix is drafted in the wrong place."""
    from aegis.l1_ingestion.opik import trace_lines
    from aegis.l2_normalization.normalizer import Normalizer
    from aegis.l5_detection.detectors import _evidence_from
    tb = ('Traceback (most recent call last):\n'
          '  File "/srv/app/venv/lib/python3.11/site-packages/opik/x.py", line 400, in wrapper\n'
          '  File "/srv/app/agents/classify.py", line 62, in classify_message\n'
          "NameError: name '_ALLOWED_CRM_FIELD' is not defined\n")
    trace = {"id": "t1", "name": "process_event", "start_time": "2026-12-14T13:50:00.000Z",
             "end_time": "2026-12-14T13:50:01.000Z", "duration": 1000}
    spans = [{"id": "s1", "name": "classify", "type": "llm", "start_time": "2026-12-14T13:50:00.100Z",
              "duration": 3, "parent_span_id": "x",
              "error_info": {"message": "name '_ALLOWED_CRM_FIELD' is not defined", "traceback": tb}}]
    events = list(Normalizer().feed_all([t for _, t in trace_lines(trace, spans, "process_event")]))
    failing = next(e for e in events if "llm.call" in e.text_redacted)
    evidence = _evidence_from(failing)
    assert evidence[1] == 'File "/srv/app/agents/classify.py", line 62, in classify_message'
    assert not any("site-packages" in line for line in evidence)


def test_the_push_target_is_chosen_checked_and_remembered(checkout, monkeypatch):
    """Apply asks where to push: a remote of this checkout or a repository URL.
    The answer is remembered per repository and pre-filled next time."""
    repo, remote = checkout
    git(repo, "remote", "add", "other", str(remote))
    assert publish.default_target(repo) == "team"          # upstream until chosen
    publish.save_target(repo, "other")
    assert publish.default_target(repo) == "other"
    assert publish.check_target(repo, "other") == "other"
    for url in ("https://github.com/owner/repo.git", "https://github.com/owner/repo",
                "git@github.com:owner/repo.git"):
        assert publish.check_target(repo, url) == url
    for bad in ("", "-uhack", "--upload-pack=x", "nope", "ftp://x/y", "github.com/owner/repo"):
        with pytest.raises(ValueError):
            publish.check_target(repo, bad)


def test_publish_pushes_to_the_chosen_target(checkout):
    repo, remote = checkout
    git(repo, "remote", "add", "other", str(remote))
    drill_break(repo)
    result = publish.publish(repo, FIX, "fix: chosen target", target="other")
    assert result["ok"] and result["pushed"] and result["remote"] == "other", result
    result = publish.publish(repo, FIX, "fix: x", target="--upload-pack=evil")
    assert not result["ok"] and "remote" in result["detail"]


def test_a_new_run_archives_the_previous_runs_drafts(tmp_path, monkeypatch):
    """Incident ids restart at INC-1 every run: yesterday's INC-4 draft must not
    be offered to today's unrelated INC-4."""
    from aegis import server
    monkeypatch.setattr(server, "AEGIS_HOME", tmp_path)
    old = tmp_path / "projects" / "svc" / "proposals" / "INC-4"
    old.mkdir(parents=True)
    (old / "fix.patch").write_text("old")
    server._retire_proposals("svc")
    assert not any((tmp_path / "projects" / "svc" / "proposals").iterdir())
    archived = list((tmp_path / "projects" / "svc" / "proposals-archive").glob("*/INC-4/fix.patch"))
    assert len(archived) == 1 and archived[0].read_text() == "old"
    server._retire_proposals("svc")          # nothing left: a no-op, not an error


BARE_HUNK = """--- a/app.py
+++ b/app.py
@@
-    return x.missing_attribute
+    return x.upper()
"""


def test_a_bare_hunk_header_is_numbered_and_committed(checkout):
    """The INC-6 drill: the model wrote "@@" with no line numbers. The live
    apply found the lines by content and fixed the code; git rejected the same
    patch ("No valid patches in input") and nothing was committed or pushed."""
    repo, remote = checkout
    tree = drill_break(repo)
    assert publish.number_hunks(BARE_HUNK, tree).split("\n")[2] == "@@ -2,1 +2,1 @@"
    result = publish.publish(repo, BARE_HUNK, "fix: bare hunk")
    assert result["ok"] and result["pushed"], result
    assert git(remote, "show", "aegis-atandra-changes:app.py") + "\n" == GOOD


def test_a_bare_hunk_for_code_that_is_not_there_is_left_alone(checkout):
    repo, _ = checkout
    tree = publish.ensure_worktree(repo, publish.branch_name(), "team")   # GOOD code
    assert publish.number_hunks(BARE_HUNK, tree).split("\n")[2] == "@@"
    result = publish.publish(repo, BARE_HUNK, "fix: x")
    assert not result["ok"]


def test_push_as_a_chosen_account_without_switching_gh(checkout, monkeypatch):
    """The active gh account had no access to the team repo; another logged-in
    account did. The push authenticates as the chosen one for that command
    only, and its token never appears in what Aegis reports."""
    repo, remote = checkout
    asked = []
    monkeypatch.setattr(publish, "account_token", lambda name: asked.append(name) or "ghp_SECRET123")
    seen_env = []
    real_run = subprocess.run

    def spy(cmd, *args, **kwargs):
        if cmd[:2] == ["git", "push"]:
            seen_env.append((kwargs.get("env") or {}).get("GH_TOKEN"))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(publish.subprocess, "run", spy)
    drill_break(repo)
    result = publish.publish(repo, FIX, "fix: as account", account="Nandhakishore-paideia")
    assert result["ok"] and result["pushed"], result
    assert asked == ["Nandhakishore-paideia"]
    assert seen_env == ["ghp_SECRET123"], "the push did not use the chosen account"
    assert "as Nandhakishore-paideia" in result["detail"]
    assert "ghp_SECRET123" not in str(result)


def test_account_names_are_checked_and_remembered(checkout, monkeypatch):
    repo, _ = checkout
    monkeypatch.delenv("AEGIS_GIT_ACCOUNT", raising=False)
    for bad in ("", "-x", "a/b", "a b", "--user=evil"):
        with pytest.raises(ValueError):
            publish.account_token(bad)
    assert publish.default_account(repo) == ""
    publish.save_account(repo, "Nandhakishore-paideia")
    assert publish.default_account(repo) == "Nandhakishore-paideia"
    monkeypatch.setenv("AEGIS_GIT_ACCOUNT", "someone-else")
    assert publish.default_account(repo) == "someone-else"


def test_a_token_in_git_output_is_masked(tmp_path):
    done = publish._git(tmp_path, "--version", token="ghp_SECRET123")
    assert "ghp_SECRET123" not in done.stdout + done.stderr
