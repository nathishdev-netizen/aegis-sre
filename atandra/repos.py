"""Code repositories added from the dashboard.

A repository is either a LOCAL folder the operator points at, used in place,
or a GIT url that Atandra clones into its own directory (~/.atandra/repos/<name>),
so the operator's working copies are never touched by a clone or a pull.

Read-only by default: analysis and fix drafts only read. Writing a patch into
a repository (Apply) needs `writable`, chosen per repository when it is added.

Access tokens for private remotes live in the store file with owner-only
permissions, are handed to git through its environment (never a command-line
argument, never written into the clone's .git/config) and are never listed.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from atandra.l3_storage.store import ATANDRA_HOME

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}", re.ASCII)
GIT_URL = re.compile(r"^(https://|ssh://|git@[\w.-]+:|file://)\S+$")
BRANCH = re.compile(r"^[\w./-]{1,100}$")
GIT_TIMEOUT_S = 300


class RepoError(ValueError):
    """A repository could not be added, updated or used; the message says why."""


def git_dirty(path: Path) -> bool | None:
    """True when a git working copy has uncommitted changes; None if not git."""
    try:
        out = subprocess.run(["git", "-C", str(path), "status", "--porcelain"],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return bool(out.stdout.strip())


class RepoRegistry:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else ATANDRA_HOME
        self.path = self.root / "repos.json"
        self.clones = self.root / "repos"

    # -- persistence -----------------------------------------------------------

    def _load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text())
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, entries: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(json.dumps(entries, indent=1))
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)

    def get(self, name: str) -> dict[str, Any] | None:
        return next((e for e in self._load() if e.get("name") == name), None)

    # -- what the rest of Atandra sees -------------------------------------------

    def paths(self) -> dict[str, Path]:
        """name -> folder, for every repository that still exists on disk."""
        found = {}
        for entry in self._load():
            folder = Path(entry.get("path", ""))
            if folder.is_dir():
                found[entry["name"]] = folder.resolve()
        return found

    def writable(self, name: str) -> bool:
        entry = self.get(name)
        return bool(entry and entry.get("writable"))

    def list(self) -> list[dict[str, Any]]:
        """Without secrets."""
        return [{"name": e["name"], "kind": e.get("kind", ""),
                 "target": e.get("url") or e.get("path", ""),
                 "branch": e.get("branch", ""), "writable": bool(e.get("writable")),
                 "has_token": bool(e.get("token")), "python": e.get("python", ""),
                 "present": Path(e.get("path", "")).is_dir()} for e in self._load()]

    # -- checks shared by the review and the action ----------------------------

    def check_name(self, name: str, taken: set[str]) -> None:
        if not NAME.fullmatch(name):
            raise RepoError("Use a lowercase name of letters, digits, - or _")
        if name in taken:
            raise RepoError(f"A repository called {name} already exists")

    @staticmethod
    def local_folder(path: str) -> Path:
        folder = Path(path).expanduser()
        if not folder.is_absolute():
            raise RepoError("Enter the folder's full path, e.g. /Users/you/code/project")
        if not folder.is_dir():
            raise RepoError(f"No folder at {folder}")
        return folder.resolve()

    @staticmethod
    def python(value: str) -> str:
        """A virtualenv folder or a python executable -> the executable."""
        if not value:
            return ""
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise RepoError("Enter the Python environment's full path")
        if path.is_dir():
            path = next((path / "bin" / name for name in ("python", "python3")
                         if (path / "bin" / name).is_file()), path)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise RepoError(f"No Python at {path} (give a virtualenv folder or its bin/python)")
        return str(path)

    def interpreters(self) -> dict[str, str]:
        """resolved repository path -> chosen python, for those that set one."""
        return {str(Path(e["path"]).resolve()): e["python"]
                for e in self._load() if e.get("python") and e.get("path")}

    def configure(self, name: str, python: str, writable: bool) -> dict[str, Any]:
        entries = self._load()
        entry = next((e for e in entries if e.get("name") == name), None)
        if entry is None:
            raise RepoError(f"No repository called {name}")
        entry["python"] = self.python(python) or None
        entry["writable"] = bool(writable)
        self._save([{k: v for k, v in e.items() if v is not None} for e in entries])
        return {"ok": True, "name": name, "python": entry["python"] or "found automatically",
                "writable": entry["writable"]}

    @staticmethod
    def remote(url: str, branch: str) -> None:
        if not GIT_URL.match(url):
            raise RepoError("Enter a git URL (https://…, ssh://…, git@host:… or file://…)")
        if branch and not BRANCH.match(branch):
            raise RepoError("The branch name has characters git does not allow")

    # -- actions ---------------------------------------------------------------

    def add_local(self, name: str, path: str, writable: bool,
                  python: str = "") -> dict[str, Any]:
        folder = self.local_folder(path)
        chosen = self.python(python)
        entries = self._load()
        self.check_name(name, {e["name"] for e in entries})
        entries.append({"name": name, "kind": "local", "path": str(folder),
                        "writable": bool(writable), "python": chosen or None})
        self._save([{k: v for k, v in e.items() if v is not None} for e in entries])
        return {"ok": True, "name": name, "path": str(folder)}

    def add_git(self, name: str, url: str, branch: str, writable: bool,
                token: str = "", python: str = "") -> dict[str, Any]:
        self.remote(url, branch)
        chosen = self.python(python)
        entries = self._load()
        self.check_name(name, {e["name"] for e in entries})
        target = self.clones / name
        if target.exists():
            raise RepoError(f"{target} already exists; remove it or pick another name")
        target.parent.mkdir(parents=True, exist_ok=True)
        command = ["git", "clone", "--depth", "50"]
        if branch:
            command += ["--branch", branch]
        self._git(command + ["--", url, str(target)], token)
        entries.append({"name": name, "kind": "git", "url": url, "branch": branch,
                        "path": str(target.resolve()), "writable": bool(writable),
                        "token": token or None, "python": chosen or None})
        self._save([{k: v for k, v in e.items() if v is not None} for e in entries])
        return {"ok": True, "name": name, "path": str(target)}

    def update(self, name: str) -> dict[str, Any]:
        """Bring a clone up to its remote branch. A local folder is the operator's
        own working copy: Atandra never pulls into it."""
        entry = self.get(name)
        if entry is None:
            raise RepoError(f"No repository called {name}")
        if entry.get("kind") != "git":
            return {"ok": True, "name": name, "detail": "A local folder is read as it is"}
        folder = Path(entry["path"])
        token = entry.get("token") or ""
        self._git(["git", "-C", str(folder), "fetch", "--depth", "50", "origin"], token)
        # The clone is Atandra's own copy, so it follows the remote exactly.
        ref = f"origin/{entry['branch']}" if entry.get("branch") else "FETCH_HEAD"
        self._git(["git", "-C", str(folder), "reset", "--hard", ref], "")
        head = subprocess.run(["git", "-C", str(folder), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        return {"ok": True, "name": name, "head": head}

    def remove(self, name: str) -> dict[str, Any]:
        entries = self._load()
        entry = next((e for e in entries if e.get("name") == name), None)
        if entry is None:
            raise RepoError(f"No repository called {name}")
        self._save([e for e in entries if e.get("name") != name])
        removed_copy = False
        folder = Path(entry.get("path", ""))
        # Only Atandra's own clone is deleted - never a folder the operator added.
        if entry.get("kind") == "git" and folder.parent.resolve() == self.clones.resolve():
            shutil.rmtree(folder, ignore_errors=True)
            removed_copy = True
        return {"ok": True, "name": name, "deleted_copy": removed_copy}

    # -- git -------------------------------------------------------------------

    @staticmethod
    def _git(command: list[str], token: str) -> None:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        if token:
            # Through git's environment, not argv or .git/config: the token
            # never shows in a process list and never lands in the clone.
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
                        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"})
        try:
            done = subprocess.run(command, capture_output=True, text=True,
                                  timeout=GIT_TIMEOUT_S, env=env)
        except subprocess.TimeoutExpired:
            raise RepoError("git did not finish within 5 minutes") from None
        except OSError:
            raise RepoError("git is not installed on the server") from None
        if done.returncode != 0:
            message = (done.stderr or done.stdout or "git failed").strip().splitlines()[-1]
            if token:
                message = message.replace(token, "***")
            raise RepoError(message[:300])
