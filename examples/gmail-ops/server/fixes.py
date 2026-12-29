"""Senior-approved code fixes for the Gmail agent and Gmail MS.

The investigation team stays read-only. When its answer ends with a
---FIX--- block, the Teams bridge:

  1. DRAFT   writes the exact change: a throwaway git worktree of the repo at
             the commit that is deployed, and a separate `claude -p` that may
             only Read/Edit/Grep/Glob inside it (no shell, no MCP, no web).
             The result is a unified diff. Nothing is committed or pushed.
  2. ASK     sends an approval card to the senior's 1:1 Teams chat (through a
             Workflow webhook; the senior's address lives in that Workflow).
             The card shows why, what, the files and the diff, with
             Approve / Reject links.
  3. DECIDE  a link opens a confirm page here; only its POST acts (link
             scanners and previews only GET). The token is per proposal and
             per decision, and each proposal can be decided once.
  4. PUSH    on approve only: the exact approved diff is applied on top of
             the same base commit, committed, and pushed as a NEW branch
             `atandra/fix-<slug>-<id>`. Never force, never main, never merged,
             no pull request. The deployed checkouts are never touched.

Config (from /etc/atandra/teams.env):
  TEAMS_APPROVAL_URL   Workflow webhook that posts a card in the senior's 1:1 chat
  APPROVAL_SECRET      random string; signs the Approve/Reject links
  PUBLIC_BASE_URL      where those links point, e.g. https://olahive.com/aegis-teams
  GITHUB_TOKEN         fine-grained token, Contents: read+write on GMAIL_AGENT and GMAIL_MS only
  GMAIL_AGENT_GIT_URL  default https://github.com/Destiin-AwsInfrastructure/GMAIL_AGENT.git
  GMAIL_MS_GIT_URL     default https://github.com/Destiin-AwsInfrastructure/GMAIL_MS.git
  GMAIL_AGENT_REPO     deployed checkout (read only), as for bin/code
  GMAIL_MS_REPO        deployed checkout (read only), as for bin/code
  FIX_WORKDIR          default ~/atandra-fixes
  PROPOSALS_DIR        default ~/.atandra-teams/proposals
  FIX_TIMEOUT          seconds for drafting, default 600
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger("teams-bridge.fixes")

FIX_MARKER = "---FIX---"
PROPOSAL_TTL = 7 * 24 * 3600
MAX_PATCH = 60_000
BRANCH_RE = re.compile(r"^atandra/fix-[a-z0-9][a-z0-9-]{2,60}$")
ID_RE = re.compile(r"^[a-f0-9]{8}$")
# Paths a drafted fix may never touch.
FORBIDDEN_PATH = re.compile(r"(^|/)(\.github|\.claude|\.git)(/|$)|(^|/)\.env|secret|\.pem$|\.key$",
                            re.IGNORECASE)

REPOS = {
    "agent": {"name": "GMAIL_AGENT", "url_env": "GMAIL_AGENT_GIT_URL", "deployed_env": "GMAIL_AGENT_REPO",
              "url": "https://github.com/Destiin-AwsInfrastructure/GMAIL_AGENT.git",
              "deployed": "/opt/cbt/GMAIL_MULTI_DESTINATION/GMAIL_AGENT"},
    "ms": {"name": "GMAIL_MS", "url_env": "GMAIL_MS_GIT_URL", "deployed_env": "GMAIL_MS_REPO",
           "url": "https://github.com/Destiin-AwsInfrastructure/GMAIL_MS.git",
           "deployed": "/opt/cbt/GMAIL_MS"},
}

FIXER_PROMPT = """You are making ONE small, exact code change in this repository, for review
by a senior engineer before anything is committed.

Problem found by the investigation:
{why}

Change to make:
{change}

Rules:
- Edit only what this change needs. No refactors, renames, formatting or
  unrelated clean-ups. Keep the file's existing style.
- Do not touch tests' expectations unless the change requires it; never touch
  .github, .claude, .env or secrets.
- If the change is unclear or unsafe, make NO edit and say why.
- When done, reply with 2-4 short bullets: file:line and what changed."""


# ======================================================== parsing the answer

def parse_fix(answer: str) -> tuple[str, dict | None]:
    """Splits off a trailing ---FIX--- block:
         repo: agent|ms
         title: short title
         why: one line
         change: exact description (may continue on following lines)
    Returns (answer without the block, fields) or (answer, None)."""
    if FIX_MARKER not in answer:
        return answer, None
    head, _, block = answer.partition(FIX_MARKER)
    fields: dict[str, str] = {}
    current = None
    for line in block.strip().splitlines():
        match = re.match(r"^\s*(?:[-*]\s*)?(?:\*\*)?(repo|title|why|change)(?:\*\*)?\s*:\s*(.*)$",
                         line, re.IGNORECASE)
        if match:
            current = match.group(1).lower()
            fields[current] = match.group(2).strip()
        elif current == "change":
            fields["change"] += "\n" + line
    repo = fields.get("repo", "").strip().lower()
    repo = {"gmail_agent": "agent", "gmail_ms": "ms", "gmail-agent": "agent", "gmail-ms": "ms"}.get(repo, repo)
    if repo not in REPOS or not fields.get("change", "").strip():
        return head.rstrip(), None
    fields["repo"] = repo
    fields.setdefault("title", "code fix")
    fields.setdefault("why", "")
    fields["change"] = fields["change"].strip()
    return head.rstrip(), fields


def slug(text: str) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (words[:40].rstrip("-") or "fix")


# ======================================================== proposals

@dataclass
class Proposal:
    id: str
    repo: str
    title: str
    why: str
    change: str
    thread: str
    asker: str
    base_sha: str = ""
    patch: str = ""
    files: list = field(default_factory=list)
    notes: str = ""
    created: float = field(default_factory=time.time)
    status: str = "drafting"        # drafting|pending|approving|pushed|rejected|failed|expired
    decided_at: float = 0.0
    decided_note: str = ""
    branch: str = ""
    commit: str = ""
    error: str = ""

    @property
    def repo_name(self) -> str:
        return REPOS[self.repo]["name"]

    def branch_name(self) -> str:
        return f"atandra/fix-{slug(self.title)}-{self.id}"

    def expired(self, now: float | None = None) -> bool:
        return (now or time.time()) - self.created > PROPOSAL_TTL


class Store:
    """One JSON file per proposal, mode 600. Decisions take the lock so a
    double click cannot push twice."""

    def __init__(self, directory: Path):
        self.dir = directory
        self.lock = threading.Lock()

    def path(self, pid: str) -> Path:
        if not ID_RE.match(pid or ""):
            raise KeyError(pid)
        return self.dir / f"{pid}.json"

    def new(self, fields: dict, thread: str, asker: str) -> Proposal:
        pid = secrets.token_hex(4)
        proposal = Proposal(id=pid, repo=fields["repo"], title=fields["title"][:120],
                            why=fields["why"][:1000], change=fields["change"][:4000],
                            thread=thread, asker=asker)
        self.save(proposal)
        return proposal

    def save(self, proposal: Proposal) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        tmp = self.path(proposal.id).with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(asdict(proposal), handle, indent=1)
        os.replace(tmp, self.path(proposal.id))

    def get(self, pid: str) -> Proposal | None:
        try:
            return Proposal(**json.loads(self.path(pid).read_text()))
        except (KeyError, OSError, ValueError, TypeError):
            return None

    def claim(self, pid: str, decision: str) -> Proposal | None:
        """pending -> approving|rejected, once. None if not decidable."""
        with self.lock:
            proposal = self.get(pid)
            if not proposal or proposal.status != "pending":
                return None
            if proposal.expired():
                proposal.status = "expired"
                self.save(proposal)
                return None
            proposal.status = "approving" if decision == "approve" else "rejected"
            proposal.decided_at = time.time()
            self.save(proposal)
            return proposal


def link_token(secret: str, pid: str, decision: str) -> str:
    return hmac.new(secret.encode(), f"{pid}:{decision}".encode(), hashlib.sha256).hexdigest()[:32]


def check_token(secret: str, pid: str, decision: str, token: str) -> bool:
    if not secret or decision not in ("approve", "reject") or not token:
        return False
    return hmac.compare_digest(link_token(secret, pid, decision), token)


def configured() -> list[str]:
    """Names of missing settings; empty when approvals can run."""
    return [name for name in ("TEAMS_APPROVAL_URL", "APPROVAL_SECRET", "PUBLIC_BASE_URL", "GITHUB_TOKEN")
            if not os.environ.get(name)]


# ======================================================== git

def _auth_args() -> list[str]:
    """The token goes in a per-command header, never into a remote URL or
    git config on disk."""
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        return []
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.extraHeader=Authorization: Basic {basic}"]


def git(cwd: Path | str, *args: str, auth: bool = False, stdin: str | None = None) -> str:
    cmd = ["git", "-c", "safe.directory=*"]
    if auth:
        cmd += _auth_args()
    cmd += ["-C", str(cwd), *args]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_TOKEN", "GH_"))}
    env["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env, timeout=300)
    if result.returncode:
        raise RuntimeError(f"git {args[0]} failed: {result.stderr.strip()[-600:]}")
    return result.stdout


PRE_PUSH_HOOK = """#!/bin/sh
# Installed by Atandra: this clone may only push new atandra/fix-* branches.
while read local_ref local_sha remote_ref remote_sha; do
  case "$remote_ref" in
    refs/heads/atandra/fix-*) ;;
    *) echo "atandra: refusing to push $remote_ref" >&2; exit 1 ;;
  esac
  case "$remote_sha" in
    0000000000000000000000000000000000000000) ;;
    *) echo "atandra: $remote_ref already exists; never overwrite" >&2; exit 1 ;;
  esac
done
exit 0
"""


def workdir() -> Path:
    return Path(os.environ.get("FIX_WORKDIR", str(Path.home() / "atandra-fixes")))


def ensure_clone(repo: str) -> Path:
    """A bare clone used only by Atandra, separate from the deployed checkout."""
    spec = REPOS[repo]
    path = workdir() / f"{spec['name']}.git"
    url = os.environ.get(spec["url_env"], spec["url"])
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        git(path.parent, "clone", "--bare", url, str(path), auth=True)
    hooks = path / "hooks-atandra"
    hooks.mkdir(exist_ok=True)
    hook = hooks / "pre-push"
    hook.write_text(PRE_PUSH_HOOK)
    hook.chmod(0o755)
    # Absolute, in the clone's own config, so worktrees use it too.
    git(path, "config", "core.hooksPath", str(hooks.resolve()))
    git(path, "fetch", "--prune", "origin", "+refs/heads/*:refs/heads/*", auth=True)
    return path


def deployed_sha(repo: str) -> str:
    spec = REPOS[repo]
    deployed = os.environ.get(spec["deployed_env"], spec["deployed"])
    return git(deployed, "rev-parse", "HEAD").strip()


class _Worktree:
    def __init__(self, clone: Path, sha: str, name: str):
        self.clone, self.sha = clone, sha
        self.path = workdir() / "work" / name

    def __enter__(self) -> Path:
        if self.path.exists():
            shutil.rmtree(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        git(self.clone, "worktree", "add", "--detach", str(self.path), self.sha)
        return self.path

    def __exit__(self, *exc) -> None:
        try:
            git(self.clone, "worktree", "remove", "--force", str(self.path))
        except Exception:  # noqa: BLE001
            shutil.rmtree(self.path, ignore_errors=True)
            try:
                git(self.clone, "worktree", "prune")
            except Exception:  # noqa: BLE001
                pass


# ======================================================== draft

def fixer_command(prompt: str) -> list[str]:
    claude = os.environ.get("CLAUDE_BIN", str(Path.home() / ".local/bin/claude"))
    return [claude, "-p", prompt, "--output-format", "json",
            "--tools", "Read,Edit,Grep,Glob",
            "--allowedTools", "Read,Edit,Grep,Glob",
            "--permission-mode", "acceptEdits",
            "--setting-sources", "user",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']


def run_fixer(cwd: Path, prompt: str) -> str:
    secret_env = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "TEAMS_HMAC_SECRET", "TEAMS_POST_URL",
                  "TEAMS_APPROVAL_URL", "APPROVAL_SECRET", "GITHUB_TOKEN")
    env = {k: v for k, v in os.environ.items() if k not in secret_env and not k.startswith("GH_")}
    result = subprocess.run(fixer_command(prompt), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True,
                            timeout=int(os.environ.get("FIX_TIMEOUT", "600")))
    try:
        return str(json.loads(result.stdout).get("result") or "")
    except ValueError:
        return result.stdout[-1500:] or result.stderr[-1500:]


def draft(proposal: Proposal, store: Store, fixer=run_fixer) -> Proposal:
    """Fills base_sha, patch, files and notes; status pending or failed."""
    try:
        clone = ensure_clone(proposal.repo)
        proposal.base_sha = deployed_sha(proposal.repo)
        try:
            git(clone, "cat-file", "-e", proposal.base_sha + "^{commit}")
        except RuntimeError:
            raise RuntimeError(f"the deployed commit {proposal.base_sha[:10]} is not on GitHub; "
                               "cannot base a fix on it") from None
        with _Worktree(clone, proposal.base_sha, f"draft-{proposal.id}") as tree:
            proposal.notes = fixer(tree, FIXER_PROMPT.format(why=proposal.why or proposal.title,
                                                             change=proposal.change))[:2000]
            git(tree, "add", "-A")
            proposal.patch = git(tree, "diff", "--cached", "--binary")
            proposal.files = [f for f in git(tree, "diff", "--cached", "--name-only").splitlines() if f]
        if not proposal.patch.strip():
            raise RuntimeError("the fixer made no change: " + (proposal.notes[:300] or "no reason given"))
        bad = [f for f in proposal.files if FORBIDDEN_PATH.search(f)]
        if bad:
            raise RuntimeError(f"the change touches protected files: {', '.join(bad)}")
        if len(proposal.patch) > MAX_PATCH:
            raise RuntimeError(f"the change is too large to review in Teams ({len(proposal.patch)} bytes)")
        proposal.status = "pending"
    except Exception as exc:  # noqa: BLE001
        log.exception("drafting %s failed", proposal.id)
        proposal.status, proposal.error = "failed", str(exc)[:800]
    store.save(proposal)
    return proposal


# ======================================================== push (approved only)

def push_approved(proposal: Proposal, store: Store) -> Proposal:
    """Applies the exact approved diff on the same base and pushes a new
    atandra/fix-* branch. Never force, never an existing branch."""
    try:
        if proposal.status != "approving":
            raise RuntimeError(f"proposal is {proposal.status}, not approved")
        branch = proposal.branch_name()
        if not BRANCH_RE.match(branch):
            raise RuntimeError(f"refusing branch name {branch!r}")
        clone = ensure_clone(proposal.repo)
        if git(clone, "ls-remote", "--heads", "origin", branch, auth=True).strip():
            raise RuntimeError(f"{branch} already exists on GitHub")
        with _Worktree(clone, proposal.base_sha, f"push-{proposal.id}") as tree:
            git(tree, "apply", "--index", "--whitespace=nowarn", "-", stdin=proposal.patch)
            message = (f"{proposal.title}\n\n{proposal.why}\n\n"
                       f"Drafted by Atandra from a Teams investigation (asked by {proposal.asker}).\n"
                       f"Approved in Teams{(': ' + proposal.decided_note) if proposal.decided_note else ''}.\n"
                       f"Atandra-Proposal: {proposal.id}\nBase: {proposal.base_sha}\n")
            git(tree, "-c", "user.name=Atandra", "-c",
                f"user.email={os.environ.get('ATANDRA_GIT_EMAIL', 'atandra@noreply.local')}",
                "commit", "-q", "-m", message)
            proposal.commit = git(tree, "rev-parse", "HEAD").strip()
            git(tree, "push", "origin", f"HEAD:refs/heads/{branch}", auth=True)
        proposal.branch, proposal.status = branch, "pushed"
    except Exception as exc:  # noqa: BLE001
        log.exception("pushing %s failed", proposal.id)
        proposal.status, proposal.error = "failed", str(exc)[:800]
    store.save(proposal)
    return proposal


def branch_url(proposal: Proposal) -> str:
    url = os.environ.get(REPOS[proposal.repo]["url_env"], REPOS[proposal.repo]["url"])
    return url.removesuffix(".git") + "/tree/" + proposal.branch


# ======================================================== cards and pages

def _diff_preview(patch: str, limit: int = 3500) -> str:
    text = patch if len(patch) <= limit else patch[:limit] + "\n… (cut; full diff on the confirm page)"
    return text


def approval_card(p: Proposal, base_url: str, secret: str) -> dict:
    links = {d: f"{base_url.rstrip('/')}/approval?id={p.id}&d={d}&t={link_token(secret, p.id, d)}"
             for d in ("approve", "reject")}
    facts = [{"title": "Repo", "value": p.repo_name},
             {"title": "Asked by", "value": p.asker},
             {"title": "Why", "value": p.why or p.title},
             {"title": "Files", "value": ", ".join(p.files) or "-"},
             {"title": "Based on", "value": f"deployed commit {p.base_sha[:10]}"},
             {"title": "If approved", "value": f"pushed to new branch {p.branch_name()} - never merged"}]
    return {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard", "version": "1.4", "msteams": {"width": "Full"},
        "fallbackText": f"Atandra asks approval for a code change in {p.repo_name}: {p.title}",
        "body": [
            {"type": "TextBlock", "text": f"🛠 Approve code change? {p.title}", "wrap": True,
             "size": "Large", "weight": "Bolder"},
            {"type": "FactSet", "facts": facts},
            {"type": "TextBlock", "text": "**What changes**", "wrap": True, "spacing": "Medium"},
            {"type": "TextBlock", "text": p.notes or p.change, "wrap": True},
            {"type": "TextBlock", "text": _diff_preview(p.patch), "wrap": True,
             "fontType": "Monospace", "size": "Small", "spacing": "Medium"},
            {"type": "TextBlock", "isSubtle": True, "size": "Small", "wrap": True,
             "text": "Nothing changes until you approve. Each link asks you to confirm."},
        ],
        "actions": [
            {"type": "Action.OpenUrl", "title": "✅ Approve", "url": links["approve"]},
            {"type": "Action.OpenUrl", "title": "🚫 Reject", "url": links["reject"]},
        ],
    }


def notice_card(text: str, facts: list | None = None, color: str = "Default") -> dict:
    body = [{"type": "TextBlock", "text": text, "wrap": True, "weight": "Bolder", "color": color}]
    if facts:
        body.append({"type": "FactSet", "facts": facts})
    first = re.sub(r"[*_`]", "", text)[:300]
    return {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard", "version": "1.4", "msteams": {"width": "Full"},
            "fallbackText": first, "speak": first, "body": body}


def _esc(text: str) -> str:
    import html
    return html.escape(text or "", quote=True)


def confirm_page(p: Proposal | None, decision: str, token: str, ok: bool) -> str:
    if not ok or p is None:
        return _page("Link not valid", "<p>This approval link is wrong or has expired.</p>")
    if p.status != "pending" or p.expired():
        state = "expired" if p.status == "pending" else p.status
        return _page("Already decided", f"<p>This change is <b>{_esc(state)}</b>. Nothing else will happen.</p>")
    verb = "Approve and push branch" if decision == "approve" else "Reject"
    effect = (f"Pushes the diff below to the new branch <code>{_esc(p.branch_name())}</code> in "
              f"{_esc(p.repo_name)}. It is <b>not merged</b> and no pull request is opened."
              if decision == "approve" else "Nothing is pushed. The requester is told it was rejected.")
    return _page(f"{verb}?", f"""
<p><b>{_esc(p.title)}</b> - {_esc(p.repo_name)}</p>
<p>{_esc(p.why)}</p>
<p>{effect}</p>
<form method="post">
  <input type="hidden" name="id" value="{_esc(p.id)}">
  <input type="hidden" name="d" value="{_esc(decision)}">
  <input type="hidden" name="t" value="{_esc(token)}">
  <label>Note (optional)<br><input name="note" maxlength="300" style="width:100%"></label><br><br>
  <button type="submit">{_esc(verb)}</button>
</form>
<h3>Diff</h3><pre>{_esc(p.patch)}</pre>""")


def _page(title: str, body: str) -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Atandra - {_esc(title)}</title>
<style>body{{font:15px system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#222}}
pre{{background:#f4f4f4;padding:1rem;overflow:auto;font-size:12px}}button{{font-size:15px;padding:.5rem 1.2rem}}
code{{background:#f4f4f4;padding:0 .3rem}}</style></head>
<body><h2>{_esc(title)}</h2>{body}</body></html>"""
