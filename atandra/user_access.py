"""Small SQLite user and project-access store for the hosted dashboard."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

ITERATIONS = 310_000


class UserAccess:
    def __init__(self, path: Path | None = None):
        path = path or Path(os.environ.get("ATANDRA_ACCESS_DB", str(Path(os.environ.get("ATANDRA_DATA_DIR", "~/.atandra")).expanduser() / "access.db"))).expanduser()
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=5) as db:
            db.execute("PRAGMA journal_mode=WAL")
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    name TEXT NOT NULL, password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin','member')),
                    active INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_projects (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    project TEXT NOT NULL, PRIMARY KEY(user_id, project)
                );
                CREATE TABLE IF NOT EXISTS teams (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE
                );
                CREATE TABLE IF NOT EXISTS team_members (
                    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    PRIMARY KEY(team_id, user_id)
                );
            """)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        self.bootstrap()

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _hash(password: str, salt: bytes | None = None) -> str:
        salt = salt or secrets.token_bytes(16)
        value = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
        return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${value.hex()}"

    @staticmethod
    def _check(password: str, encoded: str) -> bool:
        try:
            algorithm, count, salt, expected = encoded.split("$")
            if algorithm != "pbkdf2_sha256":
                return False
            actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(count)).hex()
            return hmac.compare_digest(actual, expected)
        except (ValueError, TypeError):
            return False

    def bootstrap(self) -> None:
        email, password = os.getenv("ATANDRA_INITIAL_ADMIN_EMAIL", "").strip(), os.getenv("ATANDRA_INITIAL_ADMIN_PASSWORD", "")
        if not email or not password:
            return
        if os.getenv("ATANDRA_AUTH_ENABLED", "false").lower() != "true":
            # Without sign-in nobody uses the account, so a weak setting must not stop the service.
            return
        with self.db() as db:
            exists = db.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone()
            if not exists:
                if len(password) < 8:
                    raise RuntimeError("ATANDRA_INITIAL_ADMIN_PASSWORD must be at least 8 characters")
                db.execute("INSERT INTO users(id,email,name,password_hash,role,active,must_change_password,created_at) VALUES(?,?,?,?, 'admin',1,1,?)",
                           (uuid.uuid4().hex, email, email.partition("@")[0], self._hash(password), time.time()))

    def public(self, row):
        with self.db() as db:
            projects = [r[0] for r in db.execute("SELECT project FROM user_projects WHERE user_id=? ORDER BY project", (row["id"],))]
        return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"],
                "active": bool(row["active"]), "must_change_password": bool(row["must_change_password"]), "projects": projects}

    def login(self, email: str, password: str):
        with self.db() as db:
            row = db.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email.strip(),)).fetchone()
        if not row or not row["active"] or not self._check(password, row["password_hash"]):
            raise HTTPException(401, "Email or password is incorrect")
        return self.public(row)

    def list_users(self):
        with self.db() as db:
            rows = db.execute("SELECT * FROM users ORDER BY email").fetchall()
        return [self.public(row) for row in rows]

    def create(self, email: str, name: str, password: str, role: str, projects: list[str]):
        email = email.strip().lower()
        name = name.strip()
        projects = sorted(set(p.strip() for p in projects if p.strip()))
        if "@" not in email or len(email) > 254 or not name or len(name) > 120:
            raise HTTPException(422, "Enter a valid email and display name")
        if len(password) < 8:
            raise HTTPException(422, "Password must be at least 8 characters")
        if role not in ("admin", "member"):
            raise HTTPException(422, "Role must be admin or member")
        user_id = uuid.uuid4().hex
        try:
            with self.db() as db:
                db.execute("INSERT INTO users VALUES(?,?,?,?,?,1,1,?)",
                           (user_id, email, name, self._hash(password), role, time.time()))
                db.executemany("INSERT INTO user_projects(user_id,project) VALUES(?,?)", [(user_id, p) for p in projects])
        except sqlite3.IntegrityError:
            raise HTTPException(409, "A user with this email already exists") from None
        with self.db() as db:
            return self.public(db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def set_active(self, user_id: str, active: bool):
        with self.db() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, "User not found")
            if row["role"] == "admin" and active == 0:
                admins = db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
                if admins <= 1:
                    raise HTTPException(409, "Keep at least one active administrator")
            db.execute("UPDATE users SET active=? WHERE id=?", (int(active), user_id))
        with self.db() as db:
            return self.public(db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def update(self, user_id: str, *, active: bool | None = None, role: str | None = None,
               projects: list[str] | None = None, password: str | None = None):
        if role is not None and role not in ("admin", "member"):
            raise HTTPException(422, "Role must be admin or member")
        with self.db() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, "User not found")
            next_role = role or row["role"]
            next_active = row["active"] if active is None else int(active)
            if row["role"] == "admin" and (next_role != "admin" or not next_active):
                count = db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
                if count <= 1:
                    raise HTTPException(409, "Keep at least one active administrator")
            db.execute("UPDATE users SET role=?, active=? WHERE id=?", (next_role, next_active, user_id))
            if password is not None:
                if len(password) < 8:
                    raise HTTPException(422, "Temporary password must be at least 8 characters")
                db.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE id=?",
                           (self._hash(password), user_id))
            if projects is not None:
                cleaned = sorted(set(p.strip() for p in projects if p.strip()))
                db.execute("DELETE FROM user_projects WHERE user_id=?", (user_id,))
                db.executemany("INSERT INTO user_projects(user_id,project) VALUES(?,?)",
                               [(user_id, p) for p in cleaned])
        with self.db() as db:
            return self.public(db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def change_password(self, user_id: str, password: str):
        if len(password) < 8:
            raise HTTPException(422, "Password must be at least 8 characters")
        with self.db() as db:
            if not db.execute("SELECT 1 FROM users WHERE id=? AND active=1", (user_id,)).fetchone():
                raise HTTPException(401, "Authentication required")
            db.execute("UPDATE users SET password_hash=?, must_change_password=0 WHERE id=?",
                       (self._hash(password), user_id))

    def can_access(self, user: dict, project: str):
        if user["role"] == "admin":
            return True
        with self.db() as db:
            return db.execute("SELECT 1 FROM user_projects WHERE user_id=? AND project=?",
                              (user["id"], project)).fetchone() is not None

    def current(self, user_id: str):
        with self.db() as db:
            row = db.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
        if not row:
            raise HTTPException(401, "Authentication required")
        return self.public(row)

    def list_teams(self):
        with self.db() as db:
            teams = db.execute("SELECT id,name FROM teams ORDER BY name").fetchall()
            return [{"id": team["id"], "name": team["name"], "members": [r[0] for r in db.execute(
                "SELECT user_id FROM team_members WHERE team_id=? ORDER BY user_id", (team["id"],))]} for team in teams]

    def save_team(self, name: str, members: list[str], team_id: str | None = None):
        name = name.strip()
        members = sorted(set(member.strip() for member in members if member.strip()))
        if not name or len(name) > 100:
            raise HTTPException(422, "Team name must be 1 to 100 characters")
        with self.db() as db:
            try:
                if team_id:
                    if not db.execute("SELECT 1 FROM teams WHERE id=?", (team_id,)).fetchone():
                        raise HTTPException(404, "Team not found")
                    db.execute("UPDATE teams SET name=? WHERE id=?", (name, team_id))
                    db.execute("DELETE FROM team_members WHERE team_id=?", (team_id,))
                else:
                    team_id = uuid.uuid4().hex
                    db.execute("INSERT INTO teams(id,name) VALUES(?,?)", (team_id, name))
                known = {r[0] for r in db.execute("SELECT id FROM users WHERE active=1")}
                if any(member not in known for member in members):
                    raise HTTPException(422, "Teams can include active users only")
                db.executemany("INSERT INTO team_members(team_id,user_id) VALUES(?,?)",
                               [(team_id, member) for member in members])
            except sqlite3.IntegrityError:
                raise HTTPException(409, "A team with this name already exists") from None
        return next(team for team in self.list_teams() if team["id"] == team_id)

    def delete_team(self, team_id: str):
        with self.db() as db:
            cursor = db.execute("DELETE FROM teams WHERE id=?", (team_id,))
            if cursor.rowcount == 0:
                raise HTTPException(404, "Team not found")
