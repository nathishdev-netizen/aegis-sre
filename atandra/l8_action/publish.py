"""After an approved Apply: commit the same fix on one branch and push it.

Apply writes the patch into the running checkout, so the service reloads and
the fix can be verified live. That leaves the change as an uncommitted edit,
mixed in with whatever else the developer has open. This module records the
exact approved patch somewhere reviewable instead: a commit on one fix branch
(ATANDRA_FIX_BRANCH, default "atandra-changes"), made in a separate git
worktree under the Atandra data dir and pushed to the checkout's own remote.

What it never does, structurally:
  - touch the developer's checkout: no checkout, no stash, no stage, no commit
    there. The worktree is a second directory with its own index.
  - force-push, push to the branch the checkout is on, merge, or open a PR.
  - commit anything but the approved patch. The patch is applied to the
    branch with `git apply`; if it does not apply cleanly the publish stops and
    says why, rather than copying whole files (which could sweep unrelated
    edits into the commit).

Off with ATANDRA_PUBLISH_FIXES=false. Push skipped with ATANDRA_PUSH_FIXES=false.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from app.core.fileio import write_text_atomic

DEFAULT_BRANCH = "atandra-changes"
_SAFE_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,120}$")


def enabled() -> bool:
    return os.environ.get("ATANDRA_PUBLISH_FIXES", "true").lower() not in {"0", "false", "no"}


def branch_name() -> str:
    name = os.environ.get("ATANDRA_FIX_BRANCH", DEFAULT_BRANCH).strip()
    if not _SAFE_BRANCH.match(name) or ".." in name or name.endswith((".lock", "/")):
        raise ValueError(f"ATANDRA_FIX_BRANCH is not a safe branch name: {name!r}")
    return name


def _git(cwd: Path, *args: str, timeout: float = 60, token: str = "") -> subprocess.CompletedProcess:
    # GIT_TERMINAL_PROMPT=0: a push that needs credentials fails with a message
    # instead of hanging the worker on a prompt nobody can answer.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        # Read by `gh auth git-credential`, the helper git uses for github.com:
        # this one command authenticates as the chosen account, and the
        # machine's active gh account is left exactly as it was.
        env["GH_TOKEN"] = token
    done = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True,
                          timeout=timeout, env=env)
    if token:
        done.stdout = (done.stdout or "").replace(token, "***")
        done.stderr = (done.stderr or "").replace(token, "***")
    return done


# -- which GitHub account pushes ---------------------------------------------
#
# A machine can be logged in to several GitHub accounts with `gh`, and git
# uses whichever is active - here an account with no access to the team repo,
# so every push answered "Repository not found". The account is chosen per
# repository in the Apply form (or ATANDRA_GIT_ACCOUNT) and remembered.

_ACCOUNT = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_accounts_cache: tuple[float, list[str]] = (0.0, [])


def gh_accounts() -> list[str]:
    """GitHub accounts `gh` is logged in to (cached for a minute)."""
    import time as _time
    global _accounts_cache
    if _time.time() - _accounts_cache[0] < 60:
        return _accounts_cache[1]
    try:
        out = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=15)
        found = re.findall(r"Logged in to github\.com account (\S+)", out.stdout + out.stderr)
    except (OSError, subprocess.SubprocessError):
        found = []
    _accounts_cache = (_time.time(), found)
    return found


def account_token(account: str) -> str:
    """The token gh holds for this account. Never logged or returned to a page."""
    account = (account or "").strip()
    if not _ACCOUNT.match(account):
        raise ValueError(f"'{account}' is not a GitHub account name")
    try:
        out = subprocess.run(["gh", "auth", "token", "--user", account],
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"could not ask gh for {account}'s login: {exc}")
    token = out.stdout.strip()
    if out.returncode != 0 or not token:
        raise ValueError(f"gh is not logged in as {account} - run `gh auth login` for that account")
    return token


def _accounts_file() -> Path:
    home = Path(os.environ.get("ATANDRA_DATA_DIR", "~/.atandra")).expanduser()
    return home / "fix-accounts.json"


def saved_account(repo: Path) -> str:
    try:
        return str(json.loads(_accounts_file().read_text()).get(str(Path(repo).resolve()), ""))
    except (OSError, ValueError, AttributeError):
        return ""


def save_account(repo: Path, account: str) -> None:
    path = _accounts_file()
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[str(Path(repo).resolve())] = account
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(data, indent=1))


def default_account(repo: Path) -> str:
    """The configured account, else this repository's saved one, else "" (gh's active account)."""
    return os.environ.get("ATANDRA_GIT_ACCOUNT", "").strip() or saved_account(repo)


def is_git_repo(repo: Path) -> bool:
    try:
        return _git(repo, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"
    except (OSError, subprocess.SubprocessError):
        return False


def remote_for(repo: Path) -> str:
    """The remote this checkout's own branch tracks, else origin."""
    chosen = os.environ.get("ATANDRA_FIX_REMOTE", "").strip()
    if chosen:
        return chosen
    upstream = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if upstream.returncode == 0 and "/" in upstream.stdout:
        return upstream.stdout.strip().split("/", 1)[0]
    return "origin"


# -- where to push ------------------------------------------------------------
#
# Asked in the Apply form and remembered per repository, so the second Apply
# shows the answer the operator gave the first time. A target is either a
# remote this checkout already has ("paideia") or a repository URL; a URL is
# pushed to directly - Atandra never adds a remote to the operator's checkout.

_URL = re.compile(r"^(https://[\w.-]+(:\d+)?/[\w.~-]+(/[\w.~-]+)+?(\.git)?/?"
                  r"|git@[\w.-]+:[\w.~-]+(/[\w.~-]+)+?(\.git)?"
                  r"|ssh://[\w.@-]+(:\d+)?/[\w.~-]+(/[\w.~-]+)+?(\.git)?)$")


def _targets_file() -> Path:
    home = Path(os.environ.get("ATANDRA_DATA_DIR", "~/.atandra")).expanduser()
    return home / "fix-targets.json"


def saved_target(repo: Path) -> str:
    try:
        return str(json.loads(_targets_file().read_text()).get(str(Path(repo).resolve()), ""))
    except (OSError, ValueError, AttributeError):
        return ""


def save_target(repo: Path, target: str) -> None:
    path = _targets_file()
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[str(Path(repo).resolve())] = target
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(data, indent=1))


def check_target(repo: Path, target: str) -> str:
    """A known remote of this checkout, or a repository URL - nothing else.

    Anything else ends up as an argument to `git push`; a value starting with
    "-" would be read as an option.
    """
    target = (target or "").strip()
    if not target or target.startswith("-"):
        raise ValueError("Enter a remote name or a repository URL to push to")
    if _URL.match(target):
        return target
    remotes = _git(repo, "remote").stdout.split()
    if target in remotes:
        return target
    raise ValueError(f"'{target}' is not a remote of this repository"
                     + (f" ({', '.join(remotes)})" if remotes else "")
                     + " and not a repository URL")


def default_target(repo: Path) -> str:
    """The saved choice, else the configured remote, else the upstream remote."""
    return saved_target(repo) or remote_for(repo)


def target_url(repo: Path, target: str) -> str:
    """Where a target really points, for showing before approval."""
    if _URL.match(target):
        return target
    got = _git(repo, "remote", "get-url", target)
    url = got.stdout.strip() if got.returncode == 0 else ""
    return re.sub(r"//[^@/]+@", "//", url)   # never show embedded credentials


def worktree_dir(repo: Path, branch: str) -> Path:
    home = Path(os.environ.get("ATANDRA_DATA_DIR", "~/.atandra")).expanduser()
    key = hashlib.sha256(str(repo.resolve()).encode()).hexdigest()[:12]
    return home / "worktrees" / f"{repo.name}-{key}" / branch.replace("/", "-")


def ensure_worktree(repo: Path, branch: str, remote: str, token: str = "") -> Path:
    """The fix branch checked out in its own directory, created on first use
    from the remote branch if it exists, else from the checkout's HEAD."""
    target = worktree_dir(repo, branch)
    listed = _git(repo, "worktree", "list", "--porcelain").stdout
    for block in listed.split("\n\n"):
        if f"branch refs/heads/{branch}" in block:
            path = Path(block.splitlines()[0].removeprefix("worktree ").strip())
            if path.is_dir():
                return path
    _git(repo, "worktree", "prune")
    target.parent.mkdir(parents=True, exist_ok=True)
    if _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        done = _git(repo, "worktree", "add", str(target), branch)
    else:
        start = "HEAD"
        if _git(repo, "ls-remote", "--exit-code", "--heads", remote, branch, timeout=60,
                token=token).returncode == 0:
            # FETCH_HEAD, not refs/remotes/<remote>: the target may be a URL.
            if _git(repo, "fetch", remote, branch, timeout=120, token=token).returncode == 0:
                start = "FETCH_HEAD"
        done = _git(repo, "worktree", "add", "-b", branch, str(target), start)
    if done.returncode != 0:
        raise RuntimeError(f"could not create the fix worktree: {(done.stderr or done.stdout).strip()[-300:]}")
    return target


def recorded_on_branch(repo: Path, files: list[str], branch: str | None = None) -> set[str]:
    """Files whose uncommitted content in the checkout is already committed on
    the fix branch. Applying on top of those mixes nothing unrecorded in."""
    branch = branch or branch_name()
    out = set()
    for name in files:
        path = repo / name
        if not path.is_file():
            continue
        shown = subprocess.run(["git", "show", f"refs/heads/{branch}:{name}"], cwd=repo,
                               capture_output=True, timeout=30)
        if shown.returncode == 0 and shown.stdout == path.read_bytes():
            out.add(name)
    return out


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def number_hunks(patch: str, tree: Path) -> str:
    """Give bare "@@" hunk headers the line numbers git requires.

    Models often write "@@" alone. Atandra's own apply finds the lines by
    content, so the live fix landed - but `git apply` rejects the same text as
    "No valid patches in input", and the fix was never committed. The old
    side of each hunk (context and removed lines) is located in the branch's
    copy of the file; a hunk that cannot be found exactly once is left as it
    is, so a patch for different code still fails the check rather than
    landing somewhere it guessed.
    """
    lines = patch.split("\n")
    out: list[str] = []
    path = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("+++ "):
            path = line[4:].strip().removeprefix("b/")
        if line.startswith("@@") and not _HUNK.match(line):
            body = []
            j = i + 1
            while j < len(lines) and not lines[j].startswith(("@@", "--- ", "diff ")):
                body.append(lines[j])
                j += 1
            while body and body[-1] == "":
                body.pop()
            old = [b[1:] for b in body if b[:1] in (" ", "-")]
            new = [b[1:] for b in body if b[:1] in (" ", "+")]
            header = line
            try:
                source = (tree / path).read_text().split("\n") if path else []
            except OSError:
                source = []
            hits = [k for k in range(len(source) - len(old) + 1)
                    if old and source[k:k + len(old)] == old]
            if len(hits) == 1:
                start = hits[0] + 1
                header = f"@@ -{start},{len(old)} +{start},{len(new)} @@"
            out.append(header)
            out.extend(body)
            i = j
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def publish(repo: str | Path, patch: str, message: str, target: str = "",
            account: str = "") -> dict[str, Any]:
    """Commit the approved patch on the fix branch and push it. Never raises."""
    repo = Path(repo).resolve()
    if not enabled():
        return {"ok": False, "skipped": True, "detail": "publishing fixes is off (ATANDRA_PUBLISH_FIXES=false)"}
    if not is_git_repo(repo):
        return {"ok": False, "skipped": True, "detail": "not a git repository - the fix stays in the working tree only"}
    try:
        branch = branch_name()
        remote = check_target(repo, target) if target.strip() else remote_for(repo)
        if _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch:
            return {"ok": False, "detail": f"the checkout itself is on {branch}; refusing to commit into it"}
        token = account_token(account) if account.strip() else ""
        tree = ensure_worktree(repo, branch, remote, token)
        patch = number_hunks(patch, tree)
        with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False) as handle:
            handle.write(patch if patch.endswith("\n") else patch + "\n")
            patch_file = handle.name
        try:
            # Model-written patches often carry no context lines ("@@ -62 +62 @@"
            # and just the -/+ pair). Plain `git apply` rejects those outright;
            # --unidiff-zero accepts them, still matching the removed line
            # exactly, so a wrong base still fails the check.
            flags = ("--recount",)
            check = _git(tree, "apply", "--check", *flags, patch_file)
            if check.returncode != 0:
                flags = ("--recount", "--unidiff-zero")
                check = _git(tree, "apply", "--check", *flags, patch_file)
            if check.returncode != 0:
                return {"ok": False, "branch": branch, "worktree": str(tree),
                        "detail": "the fix does not apply to " + branch + " - the code it was drafted "
                                  "against is not committed there: " + (check.stderr or "").strip()[-300:]}
            _git(tree, "apply", "--index", *flags, patch_file)
        finally:
            os.unlink(patch_file)
        commit = _git(tree, "commit", "-m", message)
        if commit.returncode != 0:
            return {"ok": False, "branch": branch, "detail": (commit.stderr or commit.stdout).strip()[-300:]}
        sha = _git(tree, "rev-parse", "HEAD").stdout.strip()
        result = {"ok": True, "branch": branch, "remote": remote, "commit": sha, "worktree": str(tree), "pushed": False}
        if os.environ.get("ATANDRA_PUSH_FIXES", "true").lower() in {"0", "false", "no"}:
            result["detail"] = f"committed {sha[:10]} on {branch}; push is off (ATANDRA_PUSH_FIXES=false)"
            return result
        # -u only for a named remote; a URL has no remote-tracking branch to set.
        upstream = () if _URL.match(remote) else ("-u",)
        pushed = _git(tree, "push", *upstream, remote, f"{branch}:{branch}", timeout=180, token=token)
        result["pushed"] = pushed.returncode == 0
        as_whom = f" as {account.strip()}" if account.strip() else ""
        result["account"] = account.strip()
        result["detail"] = (f"committed {sha[:10]} on {branch} and pushed to {remote}{as_whom}" if result["pushed"] else
                            f"committed {sha[:10]} on {branch}; push to {remote}{as_whom} failed: "
                            + (pushed.stderr or pushed.stdout).strip()[-300:])
        return result
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        return {"ok": False, "detail": f"{exc.__class__.__name__}: {exc}"}
