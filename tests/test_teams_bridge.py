"""Teams bridge: signature, sender and thread handling, following the agent
team from Claude Code's real stream-json events, and the cards it posts.
No network and no real Claude: a fake `claude` script replays events."""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests/fixtures/claude_stream_two_agents.jsonl"

_spec = importlib.util.spec_from_file_location(
    "teams_bridge", ROOT / "examples/gmail-ops/server/teams-bridge.py")
tb = importlib.util.module_from_spec(_spec)
sys.modules["teams_bridge"] = tb          # dataclasses look the module up
_spec.loader.exec_module(tb)


def _events():
    return [json.loads(line) for line in FIXTURE.read_text().splitlines()]


# ---------------------------------------------------------------- requests

def test_hmac_accepts_teams_signature_and_rejects_others():
    secret = base64.b64encode(b"k" * 32).decode()
    body = b'{"text": "hi"}'
    good = base64.b64encode(hmac.new(b"k" * 32, body, hashlib.sha256).digest()).decode()
    assert tb.verify_hmac(body, "HMAC " + good, secret)
    assert not tb.verify_hmac(body + b" ", "HMAC " + good, secret)
    assert not tb.verify_hmac(body, "Bearer " + good, secret)
    assert not tb.verify_hmac(body, "HMAC " + good, "")


def test_question_strips_mention_and_html():
    assert tb.question_from("<at>Atandra</at> why did X&nbsp;fail?<br>today") == "why did X fail?\ntoday"


def test_question_keeps_text_wrapped_in_a_mention_and_arrows():
    wrapped = "<p><at>Atandra what's in Automation Query → Manual Handover?</at></p>"
    assert tb.question_from(wrapped) == "Atandra what's in Automation Query → Manual Handover?"
    assert tb.question_from("<p><at>Atandra</at>&nbsp;what&#39;s in A &rarr; B?</p>") == "what's in A → B?"


def test_allowed_users_is_case_insensitive():
    assert tb.allowed_users(" AbC-1 , def-2,") == {"abc-1", "def-2"}


def test_thread_root_for_new_post_and_for_reply():
    new_post = {"id": "1700000000001", "conversation": {"id": "19:abc@thread.tacv2"}}
    in_thread = {"id": "1700000000555",
                 "conversation": {"id": "19:abc@thread.tacv2;messageid=1700000000001"}}
    assert tb.thread_root(new_post) == "1700000000001"
    assert tb.thread_root(in_thread) == "1700000000001"


# ---------------------------------------------------------------- following the team

def test_tracker_follows_real_background_agents():
    clock = iter(range(0, 1000, 5))
    tracker = tb.Tracker(clock=lambda: next(clock))
    for event in _events():
        tracker.feed(event)

    names = sorted(run.name for run in tracker.agents.values())
    assert names == ["counter", "greeter"]
    assert all(run.status == "completed" for run in tracker.agents.values())
    counter = next(r for r in tracker.agents.values() if r.name == "counter")
    assert counter.tools == ["ls |"]                     # the agent's own Bash call
    progress = tracker.take_progress()
    assert sum(line.startswith("▶") for line in progress) == 2
    assert sum(line.startswith("✅") for line in progress) == 2
    assert tracker.take_progress() == []                 # taken once
    # Background agents produce several results; the last is the answer.
    assert tracker.got_result and tracker.result.startswith("The counter agent")
    assert tracker.session_id


def test_short_tool_names():
    assert tb.short_tool("mcp__atandra__ms_workers") == "ms_workers"
    assert tb.short_tool("mcp__playwright__browser_snapshot") == "browser snapshot"
    assert tb.short_tool("Bash", {"command": "./bin/code grep agent abc handover"}) == "code grep"


# ---------------------------------------------------------------- cards

def test_split_answer_uses_marker_or_first_paragraph():
    assert tb.split_answer("⚠️ Bad.\n**Next step:** fix\n---DETAILS---\nlong") == \
        ("⚠️ Bad.\n**Next step:** fix", "long")
    assert tb.split_answer("Short.\n\nRest\n\nmore") == ("Short.", "Rest\n\nmore")
    assert tb.split_answer("Only one") == ("Only one", "")


def test_answer_card_has_summary_agents_and_details_button():
    tracker = tb.Tracker()
    for event in _events():
        tracker.feed(event)
    card = tb.answer_card("q", "✅ Fine.\n---DETAILS---\nTimeline...", tracker, 42, followup=True)
    texts = [block["text"] for block in card["body"]]
    assert texts[0] == "✅ Fine."
    assert card["body"][0]["color"] == "Good"
    assert "counter" in texts[1] and "greeter" in texts[1] and "42s" in texts[1]
    assert "follow-up" in texts[1]
    assert card["fallbackText"] == "✅ Fine."
    assert card["actions"][0]["type"] == "Action.ShowCard"
    assert card["actions"][0]["card"]["body"][0]["text"] == "Timeline..."


def test_summary_bullets_become_facts():
    summary = ("❌ Mail watch failed for destiin.testing@…\n"
               "- What: watch stopped 09:14, 2 auth failures\n"
               "- **Impact:** new mail not picked up\n"
               "* Cause: unknown - need MS log\n"
               "- plain point without a label")
    blocks = tb.summary_blocks(summary)
    assert blocks[0]["color"] == "Attention" and blocks[0]["weight"] == "Bolder"
    facts = blocks[1]["facts"]
    assert [f["title"] for f in facts] == ["What", "Impact", "Cause"]
    assert facts[1]["value"] == "new mail not picked up"
    assert facts[2]["value"] == "unknown - need MS log"
    assert blocks[2]["text"] == "- plain point without a label"


def test_lookup_bullets_keep_ids_as_labels():
    blocks = tb.summary_blocks("⚠️ 2 open hotel requests\n- TBR-2026-00524: Dubai · draft pending")
    assert blocks[0]["color"] == "Warning"
    assert blocks[1]["facts"][0] == {"title": "TBR-2026-00524", "value": "Dubai · draft pending"}


def test_payload_serves_thread_workflow_and_stock_workflow():
    card = tb.progress_card(["▶ a"])
    body = tb.payload(card, "1700000000001")
    assert body["thread_id"] == "1700000000001"
    assert body["card"] == card and json.loads(body["card_json"]) == card
    assert body["attachments"][0]["content"] == card


# ---------------------------------------------------------------- whole job, fake claude

@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    script = tmp_path / "claude"
    log_file = tmp_path / "argv.json"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(log_file)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"sys.stdout.write(open({str(FIXTURE)!r}).read())\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CLAUDE_BIN", str(script))
    monkeypatch.setenv("GMAIL_OPS_DIR", str(tmp_path))
    monkeypatch.setenv("TEAMS_THREAD_REPLIES", "1")
    monkeypatch.setenv("PROGRESS_EVERY", "0")
    return log_file


def test_job_posts_progress_then_answer_and_resumes_the_thread(fake_claude, tmp_path):
    sessions = tb.Sessions(tmp_path / "sessions.json")
    posted = []
    tb.handle(tb.Job("is it healthy?", "me", "T1"), sessions, post=posted.append)

    assert all(p["thread_id"] == "T1" for p in posted)
    assert len(posted) >= 2                          # progress, then the answer
    final = posted[-1]["card"]
    assert "counter" in final["body"][1]["text"]
    progress_text = " ".join(p["card"]["body"][0]["text"] for p in posted[:-1])
    assert "counter" in progress_text and "✅" in progress_text

    session = sessions.get("T1")
    assert session
    assert oct(os.stat(tmp_path / "sessions.json").st_mode & 0o777) == "0o600"

    tb.handle(tb.Job("and why?", "me", "T1"), sessions, post=posted.append)
    calls = [json.loads(line) for line in fake_claude.read_text().splitlines()]
    assert "--resume" not in calls[0]
    assert calls[1][calls[1].index("--resume") + 1] == session
    assert "--append-system-prompt" in calls[1]
    assert "follow-up" in posted[-1]["card"]["body"][1]["text"]


def test_no_progress_posts_until_thread_replies_enabled(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMS_THREAD_REPLIES", "0")
    posted = []
    tb.handle(tb.Job("q", "me", "T2"), tb.Sessions(tmp_path / "s.json"), post=posted.append)
    assert len(posted) == 1                          # only the answer
