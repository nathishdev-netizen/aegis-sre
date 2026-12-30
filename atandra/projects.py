"""Projects: the unit an operator picks, and what it is made of.

A project owns its sources (log files, or one connector) and the
repositories its code lives in. Its id is stable and is the name of the
project's data folder, so incidents, approvals, assignments and grants that
already key on the project keep working when a project gains a source or is
renamed.

Before projects existed, a project was simply the name of whatever was being
watched. `adopt` turns those data folders into projects once, so nothing an
operator already has goes missing.
"""

from __future__ import annotations

import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

MAX_ID = 200


def valid_id(project_id: str) -> bool:
    """Ids were whatever named a watched source, so they are kept as they were;
    only what cannot name a project at all is refused."""
    return (isinstance(project_id, str) and 0 < len(project_id) <= MAX_ID and project_id == project_id.strip()
            and project_id not in {".", ".."} and not any(char in project_id for char in "/\\\x00"))


MAX_NAME = 80
DEFAULT_ORGANIZATION = "default"


class ProjectError(ValueError):
    """A project change that cannot be made, in words an operator can act on."""


def slug(name: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return text[:60].rstrip("-") or "project"


class ProjectRegistry:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        with self.database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                organization_id TEXT NOT NULL DEFAULT 'default', created_at REAL NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS project_sources (
                project_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('file','connector')),
                ref TEXT NOT NULL, service TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL,
                PRIMARY KEY(project_id, kind, ref, service)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS project_repos (
                project_id TEXT NOT NULL, repo_id TEXT NOT NULL, is_default INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(project_id, repo_id)
            )""")
            db.execute("CREATE TABLE IF NOT EXISTS project_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    @contextmanager
    def database(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # -- reading ---------------------------------------------------------------

    def get(self, project_id: str) -> dict | None:
        with self.database() as db:
            row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            if row is None:
                return None
            return self._expand(db, row)

    def list(self) -> list[dict]:
        with self.database() as db:
            rows = db.execute("SELECT * FROM projects ORDER BY name COLLATE NOCASE, id").fetchall()
            return [self._expand(db, row) for row in rows]

    @staticmethod
    def _expand(db, row) -> dict:
        sources = db.execute("SELECT kind, ref, service FROM project_sources WHERE project_id=? ORDER BY position",
                             (row["id"],)).fetchall()
        repos = db.execute("SELECT repo_id, is_default FROM project_repos WHERE project_id=? ORDER BY is_default DESC, repo_id",
                           (row["id"],)).fetchall()
        return {"id": row["id"], "name": row["name"], "organization_id": row["organization_id"],
                "created_at": row["created_at"],
                "sources": [dict(source) for source in sources],
                "repositories": [{"repo_id": repo["repo_id"], "default": bool(repo["is_default"])} for repo in repos]}

    def default_repo(self, project_id: str) -> str:
        project = self.get(project_id) if project_id else None
        repos = project["repositories"] if project else []
        return repos[0]["repo_id"] if repos else ""

    # -- changing --------------------------------------------------------------

    def create(self, name: str, project_id: str = "") -> dict:
        name = self.check_name(name)
        with self.database() as db:
            if project_id:
                if not valid_id(project_id):
                    raise ProjectError("That project id cannot name a folder")
                if db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                    raise ProjectError(f"A project with id {project_id} already exists")
            else:
                project_id = base = slug(name)
                suffix = 2
                while db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                    project_id = f"{base}-{suffix}"
                    suffix += 1
            db.execute("INSERT INTO projects(id, name, organization_id, created_at) VALUES (?,?,?,?)",
                       (project_id, name, DEFAULT_ORGANIZATION, time.time()))
        return self.get(project_id)

    def ensure(self, project_id: str, name: str = "") -> dict:
        """The project with this id, created if a source was watched before it had one."""
        return self.get(project_id) or self.create(name or project_id, project_id)

    def rename(self, project_id: str, name: str) -> dict:
        name = self.check_name(name)
        self.require(project_id)
        with self.database() as db:
            db.execute("UPDATE projects SET name=? WHERE id=?", (name, project_id))
        return self.get(project_id)

    def remove(self, project_id: str) -> None:
        with self.database() as db:
            for table in ("project_sources", "project_repos"):
                db.execute(f"DELETE FROM {table} WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))

    def check_source(self, project_id: str, kind: str, ref: str, service: str = "") -> None:
        """Whether this source can join the project. The engine reads several
        files together, or one connector, but not a connector with anything else."""
        project = self.require(project_id)
        current = project["sources"]
        if any(row["kind"] == kind and row["ref"] == ref and row["service"] == service for row in current):
            raise ProjectError("This source is already part of the project")
        if kind == "connector" and current:
            raise ProjectError("A project reads one connector on its own. Remove its other sources first,"
                               " or create a separate project for this connector.")
        if kind == "file" and any(row["kind"] == "connector" for row in current):
            raise ProjectError("This project reads a connector, which cannot be combined with log files yet."
                               " Create a separate project for the file.")

    def add_source(self, project_id: str, kind: str, ref: str, service: str = "") -> dict:
        self.check_source(project_id, kind, ref, service)
        with self.database() as db:
            position = db.execute("SELECT coalesce(max(position), -1) + 1 FROM project_sources WHERE project_id=?",
                                  (project_id,)).fetchone()[0]
            db.execute("INSERT INTO project_sources(project_id, kind, ref, service, position) VALUES (?,?,?,?,?)",
                       (project_id, kind, ref, service, position))
        return self.get(project_id)

    def remove_source(self, project_id: str, kind: str, ref: str, service: str = "") -> dict:
        self.require(project_id)
        with self.database() as db:
            removed = db.execute("DELETE FROM project_sources WHERE project_id=? AND kind=? AND ref=? AND service=?",
                                 (project_id, kind, ref, service)).rowcount
        if not removed:
            raise ProjectError("This source is not part of the project")
        return self.get(project_id)

    def link_repo(self, project_id: str, repo_id: str, default: bool = True) -> dict:
        project = self.require(project_id)
        if any(row["repo_id"] == repo_id for row in project["repositories"]) and not default:
            raise ProjectError("This repository is already linked to the project")
        # The first repository linked is the one fixes use until another is chosen.
        default = default or not project["repositories"]
        with self.database() as db:
            if default:
                db.execute("UPDATE project_repos SET is_default=0 WHERE project_id=?", (project_id,))
            db.execute("""INSERT INTO project_repos(project_id, repo_id, is_default) VALUES (?,?,?)
                ON CONFLICT(project_id, repo_id) DO UPDATE SET is_default=excluded.is_default""",
                       (project_id, repo_id, int(default)))
        return self.get(project_id)

    def unlink_repo(self, project_id: str, repo_id: str) -> dict:
        self.require(project_id)
        with self.database() as db:
            was = db.execute("SELECT is_default FROM project_repos WHERE project_id=? AND repo_id=?",
                             (project_id, repo_id)).fetchone()
            if was is None:
                raise ProjectError("This repository is not linked to the project")
            db.execute("DELETE FROM project_repos WHERE project_id=? AND repo_id=?", (project_id, repo_id))
            if was["is_default"]:
                db.execute("""UPDATE project_repos SET is_default=1 WHERE project_id=? AND repo_id=(
                    SELECT repo_id FROM project_repos WHERE project_id=? ORDER BY repo_id LIMIT 1)""",
                           (project_id, project_id))
        return self.get(project_id)

    def require(self, project_id: str) -> dict:
        project = self.get(project_id) if isinstance(project_id, str) else None
        if project is None:
            raise ProjectError("Choose an existing project")
        return project

    @staticmethod
    def check_name(name: str) -> str:
        name = " ".join(str(name or "").split())
        if not name:
            raise ProjectError("Enter a project name")
        if len(name) > MAX_NAME:
            raise ProjectError(f"Use a project name of at most {MAX_NAME} characters")
        return name

    # -- the projects that existed before this registry ---------------------------

    def adopt(self, root: Path, sources: set[str], connectors: set[str], known: set[str]) -> list[str]:
        """Register the projects that existed before this registry, once.

        `known` are project names as the engine used them, taken from the
        approvals and assignments that recorded them. A data folder is only a
        fallback: its name went through the store's slug, which turns
        "signoz:api+worker" into "signoz-api-worker" and loses the connector."""
        from atandra.l3_storage.store import _slug
        with self.database() as db:
            if db.execute("SELECT 1 FROM project_meta WHERE key='adopted'").fetchone():
                return []
            db.execute("INSERT INTO project_meta(key, value) VALUES ('adopted', ?)", (str(time.time()),))
        names = {name for name in known if valid_id(name)}
        folders = {path.name for path in Path(root).iterdir() if path.is_dir()} if Path(root).is_dir() else set()
        recorded = {_slug(name) for name in names}
        names |= {folder for folder in folders if folder not in recorded and not folder.startswith((".", "_"))}
        adopted = []
        for name in sorted(names):
            if self.get(name):
                continue
            self.create(name, name)
            connector, _, services = name.partition(":")
            if name in sources:
                self.add_source(name, "file", name)
            elif connector in connectors:
                self.add_source(name, "connector", connector, ",".join(services.split("+")) if services else "")
            adopted.append(name)
        return adopted
