"""Case-file planner tests - what the workspace draws for a question.

No HTTP and no model calls: the planner runs against a real AtandraApp reading
the Shipyard example, behind a stand-in for the local operations service.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from atandra.canvas import Workspace, block, parse_line, plan  # noqa: E402
from atandra.server import AtandraApp  # noqa: E402

SHIPYARD = Path(__file__).resolve().parent.parent / "examples" / "shipyard.log"


class Operations:
    """Just the surface of LocalOperations the planner touches."""

    def __init__(self, engine, repos=None):
        self.engine = engine
        self.sources = {"shipyard": SHIPYARD}
        self.repos = repos or {}
        self.prepared = []

    @contextmanager
    def operation(self):
        yield

    def prepare(self, name, args):
        self.prepared.append((name, args))
        return {"id": "a" * 32, "operation": name}


_ENGINE = None


def _ops(**kwargs) -> Operations:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = AtandraApp("canvas-test-shipyard", str(SHIPYARD))
        _ENGINE._stop.set()
        _ENGINE._thread.join(timeout=2)
        _ENGINE.pipeline.run_once()
        _ENGINE.pipeline.drain()
    return Operations(_ENGINE, **kwargs)


def kinds(turn):
    return [block["kind"] for block in turn.blocks if block["kind"] != "activity"]


def test_lines_split_into_level_service_event_and_fields():
    line = parse_line("INFO  payment-svc    payment.authorised order_id=ORD-1 amount=17490 in 233ms")
    assert line == {"level": "INFO", "service": "payment-svc", "event": "payment.authorised",
                    "fields": {"order_id": "ORD-1", "amount": "17490"}}


def test_runs_that_complete_without_a_usual_step_are_hollow_even_before_purpose_is_marked():
    ws = Workspace(_ops().engine.state())
    hollow = {run["trace_id"]: run for run in ws.with_outcome("hollow")}
    assert set(hollow) == {"ORD-88409", "ORD-88422", "ORD-88426"}
    assert hollow["ORD-88409"]["missing"] == ["stock.reserved"]
    assert hollow["ORD-88409"]["derived"] is True
    assert {run["trace_id"] for run in ws.with_outcome("failed")} == {"ORD-88415", "ORD-88425"}


def test_a_plain_question_about_missing_stock_draws_the_hollow_case_file():
    turn = plan(_ops(), "did any order complete without reserving stock?")
    assert "completed without stock.reserved" in turn.narration
    assert kinds(turn)[:2] == ["finding", "runs"]
    assert {"compare", "evidence", "solution", "followups"} <= set(kinds(turn))
    runs = next(b for b in turn.blocks if b["kind"] == "runs")["runs"]
    assert [run["trace_id"] for run in runs] == ["ORD-88409", "ORD-88422", "ORD-88426"]


def test_every_answer_opens_with_the_steps_actually_taken():
    turn = plan(_ops(), "did any order complete without reserving stock?", {"run_id": "ORD-88409"})
    trail = turn.blocks[0]
    assert trail["kind"] == "activity"
    labels = [step["label"] for step in trail["steps"]]
    assert labels[0] == "Read 26 runs from canvas-test-shipyard"
    assert "Noted you have ORD-88409 open" in labels
    assert {"label": "Grouped them by the missing step", "detail": "3 runs skipped stock.reserved"} in trail["steps"]


def test_the_focused_run_answers_this_and_why():
    turn = plan(_ops(), "why did this fail?", {"run_id": "ORD-88415"})
    assert turn.narration.startswith("ORD-88415 failed")
    assert "run" in kinds(turn)


def test_an_explicit_run_beats_the_focused_one():
    turn = plan(_ops(), "what happened in ORD-88409", {"run_id": "ORD-88415"})
    assert turn.narration.startswith("ORD-88409 completed without")


def test_a_report_is_built_from_the_same_findings():
    turn = plan(_ops(), "write this up for the team")
    report = next(b for b in turn.blocks if b["kind"] == "report")
    headings = [section["heading"] for section in report["sections"]]
    assert headings[:2] == ["Summary", "Completed without a usual step"]
    assert "Failed runs" in headings and "Incidents" in headings


def test_asking_for_the_handoff_builds_the_report():
    turn = plan(_ops(), "write the handoff for the team")
    assert any(b["kind"] == "report" for b in turn.blocks)


def test_incident_solution_offers_a_fix_only_with_a_repository():
    without = plan(_ops(), "incident INC-1")
    actions = [s.get("action", {}).get("operation") for b in without.blocks if b["kind"] == "solution" for s in b["steps"]]
    assert "draft_fix" not in actions
    with_repo = plan(_ops(repos={"shop": SHIPYARD.parent}), "how do I fix INC-1")
    actions = [s.get("action", {}).get("operation") for b in with_repo.blocks if b["kind"] == "solution" for s in b["steps"]]
    assert "draft_fix" in actions


def test_watch_prepares_a_review_and_never_runs_it():
    ops = _ops()
    turn = plan(ops, "watch shipyard")
    assert ops.prepared == [("attach_source", {"source_id": "shipyard"})]
    assert turn.blocks[0]["kind"] == "review"
    assert turn.state["pending_approval"]["id"] == "a" * 32


def test_unlisted_actions_are_refused_from_chat():
    ops = _ops()
    turn = plan(ops, 'action wipe_project {"project": "x", "confirm_name": "x"}')
    assert ops.prepared == [] and turn.blocks == []


def test_a_pin_made_by_hand_matches_the_chat_block():

    ops = _ops()
    by_hand = block(ops.engine, "run", "ORD-88409")
    from_chat = next(b for b in plan(ops, "run ORD-88409").blocks if b["kind"] == "run")
    assert by_hand == from_chat
    assert block(ops.engine, "incident", "INC-1")["kind"] == "incident"
    assert block(ops.engine, "run", "ORD-0")["ok"] is False
