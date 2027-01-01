"""C4 - the telemetry store: enough recent data to detect and explain, no more.

Two parts, matching the doc's tiers:

  HotRing       the last few thousand events, in memory, for detectors
  ProjectStore  derived data on disk - templates and their counts

Per-project isolation is physical, not conventional. Each project gets its own
database FILE under ~/.atandra/projects/<project>/, so one project's templates
and counts cannot leak into another's even through a bug - there is no shared
table for a WHERE clause to get wrong. Atandra stores derived data heavily and
raw data lightly: templates and counts persist; raw lines stay in the
project's own log file, where they already live.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from collections import deque
from pathlib import Path
from typing import Any

from atandra.contracts.events import Event

ATANDRA_HOME = Path(os.environ.get("ATANDRA_DATA_DIR", "~/.atandra")).expanduser()


def _today() -> str:
    """This machine's date, for keys that must not wrap at midnight."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _days_ago(days: int) -> str:
    """The cutoff key for a retention window, in the same shape as a minute."""
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")


# How long per-minute template counts are kept. They answer one question -
# did this exact problem come back after the fix - and a 90-day window is
# far longer than any verification needs while bounding the one table that
# would otherwise grow for the life of the install.
MINUTE_RETENTION_DAYS = 90

# Enough history for a p95 to mean something, bounded so a long-running
# watch does not grow without limit.
KEEP_PER_OPERATION = 500

# Precedents worth keeping. Memory's value is recency as much as volume: a
# match against a system that has since been rewritten is the kind of stale
# precedent C15 warns about, so the archive is a window, not a ledger.
MAX_ARCHIVED_INCIDENTS = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS templates (
    id          TEXT PRIMARY KEY,
    pattern     TEXT NOT NULL,
    service     TEXT DEFAULT '',
    count       INTEGER DEFAULT 0,
    first_seen  TEXT DEFAULT '',
    last_seen   TEXT DEFAULT '',
    example     TEXT DEFAULT ''
);
-- Per-minute counts per template: the raw material of every detector in C8.
CREATE TABLE IF NOT EXISTS template_minutes (
    template_id TEXT NOT NULL,
    minute      TEXT NOT NULL,
    count       INTEGER DEFAULT 0,
    PRIMARY KEY (template_id, minute)
);
-- C15's memory: a resolved incident and what its fix turned out to do.
-- One row per incident (INSERT OR REPLACE), because an incident is archived
-- when it forms and again when it resolves.
-- Measured durations: the raw material of every baseline in C8.
CREATE TABLE IF NOT EXISTS durations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    component  TEXT NOT NULL,
    operation  TEXT NOT NULL,
    value_ms   REAL NOT NULL,
    observed_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS durations_key
    ON durations (source, component, operation, id);
-- Templates a human muted: noise they never want to see again.
CREATE TABLE IF NOT EXISTS suppressions (
    template_id TEXT PRIMARY KEY,
    reason      TEXT DEFAULT '',
    added_at    TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS incident_archive (
    id           TEXT PRIMARY KEY,
    opened_at    TEXT DEFAULT '',
    resolved_at  TEXT DEFAULT '',
    severity     TEXT DEFAULT '',
    signature    TEXT DEFAULT '',
    cause        TEXT DEFAULT '',
    hypothesis   TEXT DEFAULT '',
    outcome      TEXT DEFAULT '',
    outcome_note TEXT DEFAULT '',
    archived_at  TEXT DEFAULT '',
    -- Baseline medians captured when a fix was called "worked",
    -- so "did it hold?" can be measured rather than asked.
    fix_snapshot TEXT DEFAULT ''
);
"""


def _slug(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return cleaned or "default"


class HotRing:
    """The most recent events, bounded, in memory. Feeds detectors; costs nothing."""

    def __init__(self, capacity: int = 5000) -> None:
        self._items: deque[Event] = deque(maxlen=capacity)

    def add(self, event: Event) -> None:
        self._items.append(event)

    def recent(self, n: int = 100) -> list[Event]:
        items = list(self._items)
        return items[-n:]

    def __len__(self) -> int:
        return len(self._items)










class TraceIndex:
    """trace_id -> its events, for fast assembly (the doc's C4 sub-component).
    Bounded: conformance needs recent complete traces, not history."""

    def __init__(self, max_traces: int = 50) -> None:
        self.max_traces = max_traces
        self._traces: dict[str, list[Event]] = {}

    def add(self, event: Event) -> None:
        if not event.trace_id:
            return
        bucket = self._traces.setdefault(event.trace_id, [])
        bucket.append(event)
        while len(self._traces) > self.max_traces:
            oldest = next(iter(self._traces))
            del self._traces[oldest]

    def traces(self) -> dict[str, list[Event]]:
        return dict(self._traces)

    def __len__(self) -> int:
        return len(self._traces)


class ProjectStore:
    # How many archives between prunes. A DELETE scan per incident would put
    # database work in a path that runs on every resolution for no gain.
    PRUNE_EVERY = 50
    # Batches of 50 events between minute-table prunes, i.e. once every
    # ~5,000 events. Often enough to bound the table, rare enough to stay
    # off the ingest path.
    MINUTE_PRUNE_EVERY = 100

    """One project's derived data, in that project's own database file."""

    def __init__(self, project: str, root: Path | str | None = None) -> None:
        self.project = project
        base = Path(root) if root else ATANDRA_HOME / "projects"
        self.dir = base / _slug(project)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "store.db"
        self._lock = threading.Lock()
        self._conn = self._open_resilient()
        self._pending = 0
        self._archived_since_prune = 0
        self._minute_batches = 0

    def _connect(self) -> sqlite3.Connection:
        """One connection, configured for this store's actual access pattern.

        The ingest thread writes continuously while HTTP threads read on
        every dashboard poll. In SQLite's default journal mode a writer locks
        the whole file, so a poll can stall ingestion and an ingest burst can
        stall the page - the exact shape of the bug that once hung
        /api/attach until the v1 store was put into WAL. This store is newer
        and never inherited that fix. WAL lets readers and the writer run at
        the same time, and is a persistent property of the file, so opening
        an existing database upgrades it in place.
        """
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        # In-memory databases have no journal to write ahead of, and a
        # read-only directory cannot host the -wal sidecar; neither is a
        # reason to fail, so the mode is best-effort.
        if str(self.path) != ":memory:":
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
        conn.executescript(_SCHEMA)
        # IF NOT EXISTS leaves an existing table exactly as it was, so a
        # column added later never appears on a database written earlier.
        # Every store on disk predates fix_snapshot.
        try:
            columns = {row[1] for row in
                       conn.execute("PRAGMA table_info(incident_archive)")}
            if "fix_snapshot" not in columns:
                conn.execute("ALTER TABLE incident_archive "
                             "ADD COLUMN fix_snapshot TEXT DEFAULT ''")
        except sqlite3.DatabaseError:
            pass          # a store too broken to migrate is handled above
        conn.execute("PRAGMA user_version = 1")
        return conn

    def _open_resilient(self) -> sqlite3.Connection:
        """A corrupt database must cost history, never the product. The bad
        file is set aside (not deleted - it may be recoverable) and a fresh
        one is started."""
        try:
            return self._connect()
        except sqlite3.DatabaseError:
            import time as _time
            quarantine = self.path.with_suffix(
                f".corrupt-{_time.strftime('%Y%m%d-%H%M%S')}")
            try:
                self.path.rename(quarantine)
                print(f"[atandra] corrupt store set aside: {quarantine}")
            except OSError:
                pass
            return self._connect()

    def record_event(self, event: Event) -> None:
        """Fold one event into the derived tables. Raw text is NOT stored."""
        # Dated, because the log line's own time is usually just HH:MM:SS.
        # Keyed on that alone, today's 09:15 collides with yesterday's: the
        # counts wrap every 24 hours, so "has this template fired since the
        # fix?" compares a number against its own future self and a problem
        # that came back overnight reads as if it never left. The date comes
        # from this machine's clock for the same reason runs.recorded_at
        # does - a bare HH:MM carries none.
        minute = f"{_today()} {event.ts[:5]}" if event.ts else ""
        with self._lock:
            self._conn.execute(
                "INSERT INTO templates (id, pattern, service, count, first_seen,"
                " last_seen, example) VALUES (?, ?, ?, 1, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET"
                # The pattern updates on conflict because Drain widens a
                # template as it learns; the id names the cluster, the pattern
                # is its current best description.
                "   count = count + 1, last_seen = excluded.last_seen,"
                "   pattern = excluded.pattern",
                (
                    event.template_id,
                    # The TEMPLATE, not the line that happened to arrive. The
                    # masked form is what makes two lines one story, and it is
                    # the only form in which a status class survives - an
                    # access log's 200s and 502s read identically otherwise.
                    # `example` below keeps a real line for the reader.
                    str(event.fields.get("template_pattern")
                        or _first_line(event)),
                    event.service,
                    event.ts,
                    event.ts,
                    _first_line(event)[:200],
                ),
            )
            if minute:
                self._conn.execute(
                    "INSERT INTO template_minutes (template_id, minute, count)"
                    " VALUES (?, ?, 1)"
                    " ON CONFLICT(template_id, minute) DO UPDATE SET count = count + 1",
                    (event.template_id, minute),
                )
            # Commit in small batches: per-event fsync would put disk latency
            # in the ingest path for no benefit.
            self._pending += 1
            if self._pending >= 50:
                self._conn.commit()
                self._pending = 0
                self._minute_batches += 1
                # Now that the key carries a date, this table grows with time
                # rather than wrapping, so it needs the window the archive
                # already has. Pruned once every few thousand events, not per
                # event: a DELETE scan on the ingest path buys nothing.
                if self._minute_batches >= self.MINUTE_PRUNE_EVERY:
                    self._minute_batches = 0
                    self._conn.execute(
                        "DELETE FROM template_minutes WHERE minute < ?",
                        (_days_ago(MINUTE_RETENTION_DAYS),),
                    )
                    self._conn.commit()

    def archive_incident(self, record: dict[str, Any]) -> None:
        columns = ("id", "opened_at", "resolved_at", "severity", "signature",
                   "cause", "hypothesis", "outcome", "outcome_note", "archived_at")
        with self._lock:
            # An incident is archived when it FORMS and again when it
            # RESOLVES: one row per incident, updated in place. A plain
            # INSERT OR REPLACE also wiped what a human recorded in between -
            # the "worked" outcome and the fix snapshot - so a fix marked
            # working was forgotten the moment its incident resolved, and
            # "did it hold?" became unanswerable. Empty values never
            # overwrite a recorded outcome; the snapshot is never touched.
            keep = {"outcome", "outcome_note", "hypothesis"}
            updates = ", ".join(
                f"{c} = COALESCE(NULLIF(excluded.{c}, ''), {c})" if c in keep
                else f"{c} = excluded.{c}"
                for c in columns if c != "id")
            self._conn.execute(
                f"INSERT INTO incident_archive ({','.join(columns)})"
                f" VALUES ({','.join('?' for _ in columns)})"
                f" ON CONFLICT(id) DO UPDATE SET {updates}",
                tuple(str(record.get(c, "")) for c in columns),
            )
            self._archived_since_prune += 1
            # The doc allows no unbounded table, and this is the one that
            # would grow forever: every resolution archives a row. Pruned
            # periodically rather than on every insert, so a long watch does
            # not pay for a DELETE scan per incident. The oldest precedents
            # age out first - a match against a year-old system is the one
            # least likely to still be true.
            if self._archived_since_prune >= self.PRUNE_EVERY:
                self._archived_since_prune = 0
                self._conn.execute(
                    "DELETE FROM incident_archive WHERE id NOT IN ("
                    "  SELECT id FROM incident_archive"
                    "  ORDER BY archived_at DESC, id DESC LIMIT ?)",
                    (MAX_ARCHIVED_INCIDENTS,),
                )

    def add_suppression(self, template_id: str, reason: str = "") -> None:
        import time as _time
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO suppressions (template_id, reason, added_at)"
                " VALUES (?, ?, ?)",
                (template_id, reason, _time.strftime("%Y-%m-%d %H:%M")))
            self._conn.commit()

    def remove_suppression(self, template_id: str) -> None:
        """Unmute a template, on disk as well as in memory.

        Without this an undo only cleared the running detector's set, so the
        row survived and the next restart re-applied a mute the operator had
        already taken back - the exact mirror of the bug persistence was
        added to fix.
        """
        with self._lock:
            self._conn.execute(
                "DELETE FROM suppressions WHERE template_id = ?", (template_id,))
            self._conn.commit()

    def suppressions(self) -> list[dict[str, Any]]:
        with self._lock:
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT * FROM suppressions ORDER BY added_at DESC").fetchall()
        return [dict(row) for row in rows]

    def archived_incidents(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT * FROM incident_archive ORDER BY archived_at DESC, id DESC"
                " LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def _archive_key(self, incident_id: str) -> str:
        """The one archived row an incident id means: the dated key itself, or
        for a bare id ("INC-4") the most recent incident that had it.

        Ids restart at INC-1 every run, so a bare id matches one incident per
        run. Matching all of them (id LIKE 'INC-4@%') wrote today's outcome
        over every earlier INC-4 as well. Compared by prefix, not LIKE, so an
        id holding _ or % is not read as a pattern. Call with the lock held."""
        row = self._conn.execute(
            "SELECT id FROM incident_archive WHERE id = ?"
            " OR substr(id, 1, length(?) + 1) = ? || '@'"
            " ORDER BY id = ? DESC, archived_at DESC, opened_at DESC, id DESC LIMIT 1",
            (incident_id, incident_id, incident_id, incident_id)).fetchone()
        return row["id"] if row else ""

    def set_incident_outcome(self, incident_id: str, outcome: str, note: str) -> None:
        # Accepts the bare incident id or the dated archive key.
        with self._lock:
            key = self._archive_key(incident_id)
            self._conn.execute(
                "UPDATE incident_archive SET outcome = ?, outcome_note = ? WHERE id = ?",
                (outcome, note, key))
            self._conn.commit()

    def fix_snapshot(self, incident_id: str) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT fix_snapshot FROM incident_archive WHERE id = ?",
                (self._archive_key(incident_id),)).fetchone()
        return (row["fix_snapshot"] if row and row["fix_snapshot"] else "")

    def known_operations(self, source: str) -> list[tuple[str, str, int]]:
        """Every (component, operation) seen for a source, with how many samples."""
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT component, operation, COUNT(*) AS n FROM durations"
                " WHERE source = ? GROUP BY component, operation",
                (source,),
            ).fetchall()
        return [(r["component"], r["operation"], r["n"]) for r in rows]

    def samples(self, source: str, component: str, operation: str) -> list[float]:
        """The most recent measurements, oldest first.

        Ordered by id rather than timestamp: log timestamps repeat, are sometimes absent,
        and in a replayed file are not monotonic - insertion order is the only reliable
        sequence.
        """
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT value_ms FROM durations"
                " WHERE source = ? AND component = ? AND operation = ?"
                " ORDER BY id DESC LIMIT ?",
                (source, component, operation, KEEP_PER_OPERATION),
            ).fetchall()
        return [row["value_ms"] for row in reversed(rows)]

    def prune(self, source: str) -> int:
        """Drop measurements past the keep window.

        Called occasionally rather than on every insert - deleting on each write would
        put a scan in the ingest path for no benefit.
        """
        with self._lock:
            conn = self._connect()
            cursor = conn.execute(
                "DELETE FROM durations WHERE id IN ("
                "  SELECT id FROM ("
                "    SELECT id, ROW_NUMBER() OVER ("
                "      PARTITION BY component, operation ORDER BY id DESC"
                "    ) AS rank FROM durations WHERE source = ?"
                "  ) WHERE rank > ?"
                ")",
                (source, KEEP_PER_OPERATION),
            )
            conn.commit()
            return cursor.rowcount

    # -- runs --------------------------------------------------------------------
    def record_duration(self, source: str, component: str, operation: str,
                        value_ms: float, observed_at: str = "") -> None:
        """One measurement. Detection is counting; this is what it counts."""
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO durations (source, component, operation, value_ms,"
                " observed_at) VALUES (?, ?, ?, ?, ?)",
                (source, component, operation, float(value_ms), observed_at))

    def set_fix_snapshot(self, incident_id: str, snapshot: str) -> None:
        """Remember what the numbers looked like when a fix was called done."""
        with self._lock:
            self._conn.execute(
                "UPDATE incident_archive SET fix_snapshot = ? WHERE id = ?",
                (snapshot, self._archive_key(incident_id)))
            self._conn.commit()

    def flush(self) -> None:
        with self._lock:
            self._conn.commit()
            self._pending = 0

    def templates(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT * FROM templates ORDER BY count DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def template_activity(self, template_ids: list[str],
                          since_minute: str = "") -> dict[str, int]:
        """How many times each template has fired, optionally since a minute.

        template_minutes has been written on every single event since this
        store existed and read by nothing. It is what answers the only
        question that matters after a fix: did this exact problem come back?
        Latency cannot answer it - most incidents are an error, a novelty or
        a hollow run, where the timing never moved.
        """
        if not template_ids:
            return {}
        marks = ",".join("?" for _ in template_ids)
        sql = ("SELECT template_id, SUM(count) AS total FROM template_minutes"
               f" WHERE template_id IN ({marks})")
        args: list[Any] = list(template_ids)
        if since_minute:
            sql += " AND minute > ?"
            args.append(since_minute)
        sql += " GROUP BY template_id"
        with self._lock:
            self._conn.commit()
            rows = self._conn.execute(sql, args).fetchall()
        return {row["template_id"]: int(row["total"] or 0) for row in rows}

    def template_count(self) -> int:
        with self._lock:
            self._conn.commit()
            row = self._conn.execute("SELECT COUNT(*) AS n FROM templates").fetchone()
        return int(row["n"])

    def total_events(self) -> int:
        with self._lock:
            self._conn.commit()
            row = self._conn.execute(
                "SELECT COALESCE(SUM(count), 0) AS n FROM templates").fetchone()
        return int(row["n"])

    def close(self) -> None:
        with self._lock:
            self._conn.commit()
            self._conn.close()


def _first_line(event: Event) -> str:
    return event.text_redacted.splitlines()[0] if event.text_redacted else ""
