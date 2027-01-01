"""Files survive a crash mid-write, the audit log cannot fill the disk, and a
JSON log line keeps its own time."""

import json
import os
import stat

import pytest

from app.core import fileio
from app.core.fileio import write_text_atomic


# --- writing a file in one step ----------------------------------------------

def test_a_write_replaces_the_whole_file(tmp_path):
    path = tmp_path / "repos.json"
    path.write_text('{"old": true}')
    write_text_atomic(path, json.dumps({"new": True}))
    assert json.loads(path.read_text()) == {"new": True}
    assert [p.name for p in tmp_path.iterdir()] == ["repos.json"]     # no temp left behind


def test_a_write_that_fails_halfway_leaves_the_old_file_whole(tmp_path, monkeypatch):
    path = tmp_path / "watching.json"
    path.write_text('{"name": "signoz"}')

    def crash(*args):
        raise OSError("No space left on device")
    monkeypatch.setattr(fileio.os, "fsync", crash)
    with pytest.raises(OSError):
        write_text_atomic(path, json.dumps({"name": "x" * 10_000}))
    assert json.loads(path.read_text()) == {"name": "signoz"}
    assert [p.name for p in tmp_path.iterdir()] == ["watching.json"]


def test_a_private_file_stays_private(tmp_path):
    path = tmp_path / "fix-accounts.json"
    path.write_text("{}")
    path.chmod(0o600)
    write_text_atomic(path, "{}")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_no_json_state_is_written_in_place_any_more():
    """Every JSON state file goes through write_text_atomic."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    offenders = [f"{path.relative_to(root)}:{number}"
                 for folder in ("app", "atandra") for path in (root / folder).rglob("*.py")
                 for number, line in enumerate(path.read_text().splitlines(), 1)
                 if re.search(r"\.write_text\(json\.dumps|json\.dump\(", line)]
    assert offenders == []


# --- the audit log rotates ---------------------------------------------------

def test_the_audit_log_rotates_and_keeps_only_the_newest_files(tmp_path, monkeypatch):
    from atandra.l7_reasoning.governance import AuditLog
    monkeypatch.setenv("ATANDRA_AUDIT_MAX_MB", str(300 / 1024 / 1024))   # ~300 bytes
    monkeypatch.setenv("ATANDRA_AUDIT_KEEP", "2")
    audit = AuditLog(tmp_path / "audit.jsonl")
    for index in range(40):
        audit.record(task="explain_incident", call=index, padding="x" * 40)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2"]
    assert all(p.stat().st_size < 400 for p in tmp_path.iterdir())
    last = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert last[-1]["call"] == 39                       # the newest entry is kept
    newest_rotated = [json.loads(line)["call"]
                      for line in (tmp_path / "audit.jsonl.1").read_text().splitlines()]
    assert max(newest_rotated) < last[0]["call"]        # in order, nothing lost between


def test_a_small_audit_log_is_left_alone(tmp_path):
    from atandra.l7_reasoning.governance import AuditLog
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.record(task="x")
    assert [p.name for p in tmp_path.iterdir()] == ["audit.jsonl"]


# --- a JSON log line keeps its own time --------------------------------------

def _times(*lines):
    from atandra.l2_normalization.normalizer import Normalizer
    normalizer = Normalizer()
    events = []
    for line in lines:
        event = normalizer.feed(line)
        if event is not None:
            events.append(event)
    final = normalizer.flush()
    if final is not None:
        events.append(final)
    return [event.ts for event in events]


@pytest.mark.parametrize("line, clock", [
    ('{"timestamp": "2026-12-30T10:00:01.250Z", "level": "error", "msg": "boom"}', "10:00:01"),
    ('{"@timestamp": "2026-12-30T10:00:01+05:30", "message": "boom"}', "10:00:01"),
    ('{"time": "2026-12-30 09:05:07,120", "level": "info", "msg": "ok"}', "09:05:07"),
    ('{"ts": 1767085201.5, "msg": "epoch seconds"}', "09:00:01"),
    ('{"ts": 1767085201500, "msg": "epoch milliseconds"}', "09:00:01"),
])
def test_a_json_line_keeps_its_own_time(line, clock):
    assert _times(line) == [clock]


def test_a_json_line_without_a_time_gets_none_invented():
    assert _times('{"level": "info", "msg": "no time here"}') == [""]


def test_a_text_line_is_read_as_before():
    assert _times("2026-12-30T10:00:01Z ERROR [api] boom") == ["10:00:01"]
