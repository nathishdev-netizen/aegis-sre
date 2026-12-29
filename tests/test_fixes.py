"""Senior-approved fixes: parsing the team's ---FIX--- block, drafting a diff
in a throwaway worktree, the one-time approve/reject links, and pushing only
a new atandra/fix-* branch. Real git against a local "GitHub" (a bare repo);
no network and no real Claude."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "examples/gmail-ops/server"
sys.path.insert(0, str(SERVER))
import fixes  # noqa: E402

_spec = importlib.util.spec_from_file_location("teams_bridge_fx", SERVER / "teams-bridge.py")
tb = importlib.util.module_from_spec(_spec)
sys.modules["teams_bridge_fx"] = tb
_spec.loader.exec_module(tb)

SECRET = "s3cret"


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


# ---------------------------------------------------------------- parsing

def test_parse_fix_block():
    answer = ("❌ Handover on every hotel request\n- Cause: bug\n---DETAILS---\n**Timeline**\n- x\n"
              "---FIX---\nrepo: GMAIL_AGENT\ntitle: Keep budget when splitting stays\n"
              "why: split slots lose the budget\nchange: src/app/fields.py, _split():\n"
              "copy budget into every slot")
    head, fix = fixes.parse_fix(answer)
    assert head.endswith("- x") and "---FIX---" not in head
    assert fix["repo"] == "agent"
    assert fix["title"] == "Keep budget when splitting stays"
    assert fix["change"] == "src/app/fields.py, _split():\ncopy budget into every slot"


def test_parse_fix_ignores_unknown_repo_and_missing_block():
    assert fixes.parse_fix("✅ fine")[1] is None
    head, fix = fixes.parse_fix("✅ fine\n---FIX---\nrepo: crm\nchange: x")
    assert fix is None and head == "✅ fine"


def test_tokens_are_per_proposal_and_decision():
    token = fixes.link_token(SECRET, "abcd1234", "approve")
    assert fixes.check_token(SECRET, "abcd1234", "approve", token)
    assert not fixes.check_token(SECRET, "abcd1234", "reject", token)
    assert not fixes.check_token(SECRET, "abcd1235", "approve", token)
    assert not fixes.check_token("", "abcd1234", "approve", token)


def test_store_decides_once_and_files_are_private(tmp_path):
    store = fixes.Store(tmp_path / "p")
    p = store.new({"repo": "agent", "title": "t", "why": "w", "change": "c"}, "T1", "me")
    assert store.claim(p.id, "approve") is None          # still drafting
    p.status = "pending"
    store.save(p)
    assert store.claim(p.id, "approve").status == "approving"
    assert store.claim(p.id, "reject") is None           # second click does nothing
    assert oct(os.stat(store.path(p.id)).st_mode & 0o777) == "0o600"
    with pytest.raises(KeyError):
        store.path("../../etc/passwd")


# ---------------------------------------------------------------- git, end to end

@pytest.fixture
def repos(tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    seed.mkdir()
    sh(seed, "git", "init", "-q", "-b", "main")
    (seed / "app.py").write_text("BUDGET = 0\n")
    (seed / ".github").mkdir()
    (seed / ".github/ci.yml").write_text("on: push\n")
    sh(seed, "git", "add", "-A")
    sh(seed, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    origin = tmp_path / "origin.git"
    sh(tmp_path, "git", "clone", "-q", "--bare", str(seed), str(origin))
    deployed = tmp_path / "deployed"
    sh(tmp_path, "git", "clone", "-q", str(origin), str(deployed))
    monkeypatch.setenv("GMAIL_AGENT_GIT_URL", str(origin))
    monkeypatch.setenv("GMAIL_AGENT_REPO", str(deployed))
    monkeypatch.setenv("FIX_WORKDIR", str(tmp_path / "work"))
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    return {"origin": origin, "deployed": deployed, "store": fixes.Store(tmp_path / "proposals")}


def _fixer(path_to_edit, text):
    def fixer(tree, prompt):
        assert "copy budget" in prompt
        (tree / path_to_edit).write_text(text)
        return "- app.py:1 BUDGET now copied"
    return fixer


def _new(store):
    return store.new({"repo": "agent", "title": "Keep budget in split", "why": "budget lost",
                      "change": "copy budget"}, "T1", "me")


def test_draft_then_approve_pushes_only_a_new_branch(repos):
    store = repos["store"]
    p = fixes.draft(_new(store), store, fixer=_fixer("app.py", "BUDGET = 100\n"))
    assert p.status == "pending", p.error
    assert p.files == ["app.py"] and "+BUDGET = 100" in p.patch
    assert p.base_sha == sh(repos["deployed"], "git", "rev-parse", "HEAD").strip()
    assert sh(repos["deployed"], "git", "status", "--porcelain") == ""   # deployed untouched

    p = fixes.push_approved(store.claim(p.id, "approve"), store)
    assert p.status == "pushed", p.error
    assert p.branch == f"atandra/fix-keep-budget-in-split-{p.id}"
    origin = repos["origin"]
    assert sh(origin, "git", "show", f"{p.branch}:app.py") == "BUDGET = 100\n"
    assert sh(origin, "git", "show", "main:app.py") == "BUDGET = 0\n"      # main untouched
    assert "Atandra-Proposal: " + p.id in sh(origin, "git", "log", "-1", "--format=%B", p.branch)


def test_push_refused_without_approval_and_never_twice(repos):
    store = repos["store"]
    p = fixes.draft(_new(store), store, fixer=_fixer("app.py", "BUDGET = 1\n"))
    assert fixes.push_approved(p, store).status == "failed"              # pending, not approved
    p.status = "approving"
    assert fixes.push_approved(p, store).status == "pushed"
    p.status = "approving"
    again = fixes.push_approved(p, store)
    assert again.status == "failed" and "already exists" in again.error


def test_clone_hook_blocks_pushing_main(repos):
    store = repos["store"]
    fixes.draft(_new(store), store, fixer=_fixer("app.py", "BUDGET = 2\n"))
    clone = Path(os.environ["FIX_WORKDIR"]) / "GMAIL_AGENT.git"
    for target in ("refs/heads/hotfix", "refs/heads/atandra/fix-x-1"):
        sh(clone, "git", "branch", "-f", "probe", "main")
        result = subprocess.run(["git", "-C", str(clone), "push", "origin", f"probe:{target}"],
                                capture_output=True, text=True)
        if target.endswith("hotfix"):
            assert result.returncode != 0 and "refusing" in result.stderr
        else:
            assert result.returncode == 0, result.stderr
    # an existing atandra branch is never overwritten
    result = subprocess.run(["git", "-C", str(clone), "push", "--force", "origin",
                             "probe~0:refs/heads/atandra/fix-x-1"], capture_output=True, text=True)
    assert "Everything up-to-date" in result.stderr or result.returncode != 0


def test_draft_refuses_protected_files_and_empty_changes(repos):
    store = repos["store"]
    bad = fixes.draft(_new(store), store, fixer=_fixer(".github/ci.yml", "on: [push, pr]\n"))
    assert bad.status == "failed" and "protected" in bad.error
    empty = fixes.draft(_new(store), store, fixer=lambda tree, prompt: "unclear, no edit")
    assert empty.status == "failed" and "no change" in empty.error


def test_fixer_runs_without_shell_mcp_or_project_settings():
    cmd = fixes.fixer_command("x")
    assert cmd[cmd.index("--tools") + 1] == "Read,Edit,Grep,Glob"
    assert cmd[cmd.index("--setting-sources") + 1] == "user"
    assert "--strict-mcp-config" in cmd


# ---------------------------------------------------------------- bridge

@pytest.fixture
def bridge_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PROPOSALS_DIR", str(tmp_path / "proposals"))
    monkeypatch.setenv("APPROVAL_SECRET", SECRET)
    monkeypatch.setenv("TEAMS_APPROVAL_URL", "http://senior.invalid")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test/atandra-teams")
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    tb._STORE.clear()
    yield
    tb._STORE.clear()


def _pending_drafter(proposal, store):
    proposal.status, proposal.patch, proposal.files = "pending", "--- a\n+++ b\n", ["app.py"]
    proposal.base_sha = "a" * 40
    store.save(proposal)
    return proposal


def test_propose_sends_card_to_senior_and_tells_the_thread(bridge_env):
    thread, senior = [], []
    fields = {"repo": "agent", "title": "Fix it", "why": "w", "change": "c"}
    tb.propose_fix(fields, tb.Job("q", "me", "T9"), thread.append, senior.append, _pending_drafter)
    card = senior[0]["card"]
    urls = [a["url"] for a in card["actions"]]
    assert all(u.startswith("https://example.test/atandra-teams/approval?id=") for u in urls)
    assert "📨" in thread[-1]["card"]["body"][0]["text"]
    assert all(p["thread_id"] == "T9" for p in thread)


def test_propose_without_settings_only_says_so(bridge_env, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN")
    thread, senior = [], []
    tb.propose_fix({"repo": "agent", "title": "t", "why": "", "change": "c"},
                   tb.Job("q", "me", "T9"), thread.append, senior.append, _pending_drafter)
    assert senior == [] and "GITHUB_TOKEN" in json.dumps(thread)


def test_approval_links_get_shows_post_decides_once(bridge_env):
    store = tb.fix_store()
    p = _pending_drafter(store.new({"repo": "agent", "title": "t", "why": "w", "change": "c"}, "T9", "me"),
                         store)
    pushed = []
    original = tb.finish_decision
    tb.finish_decision = lambda proposal: pushed.append(proposal.status)
    server = ThreadingHTTPServer(("127.0.0.1", 0), tb.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/approval"
    token = fixes.link_token(SECRET, p.id, "approve")
    try:
        page = urllib.request.urlopen(f"{base}?id={p.id}&d=approve&t={token}").read().decode()
        assert "Approve and push branch" in page
        assert store.get(p.id).status == "pending"                # GET changed nothing

        with pytest.raises(urllib.error.HTTPError) as bad:
            urllib.request.urlopen(base, data=urllib.parse.urlencode(
                {"id": p.id, "d": "reject", "t": token}).encode())
        assert bad.value.code == 403                              # approve token can't reject

        form = urllib.parse.urlencode({"id": p.id, "d": "approve", "t": token, "note": "ok"}).encode()
        assert "Approved" in urllib.request.urlopen(base, data=form).read().decode()
        assert store.get(p.id).status == "approving" and store.get(p.id).decided_note == "ok"
        assert "Already decided" in urllib.request.urlopen(base, data=form).read().decode()
        threading.Event().wait(0.2)
        assert pushed == ["approving"]
    finally:
        server.shutdown()
        tb.finish_decision = original


def test_finish_decision_reports_to_thread_and_senior(bridge_env):
    store = tb.fix_store()
    p = _pending_drafter(store.new({"repo": "agent", "title": "t", "why": "w", "change": "c"}, "T9", "me"),
                         store)
    p = store.claim(p.id, "approve")

    def fake_push(proposal, store):
        proposal.status, proposal.branch, proposal.commit = "pushed", proposal.branch_name(), "c" * 40
        return proposal
    thread, senior = [], []
    tb.finish_decision(p, thread.append, senior.append, fake_push)
    assert thread[0]["thread_id"] == "T9" and senior[0]["thread_id"] == ""
    text = json.dumps(thread[0]["card"])
    assert "Approved and pushed" in text and "atandra/fix-t-" in text
    assert "no - a person reviews and merges" in text
