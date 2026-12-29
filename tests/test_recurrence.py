"""An error that comes back after going quiet must open a new incident.

Found in the paideia drill: Atandra restarted, replayed the morning's NameError
from Opik (novel then, incident opened and resolved), and the same error on
two fresh WhatsApp messages raised nothing - novelty fires once per template,
ever. The bug was live and Atandra was silent.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from atandra.contracts.events import Event  # noqa: E402
from atandra.l5_detection.detectors import DetectionEngine  # noqa: E402

LINE = "ERROR process_event llm.call error=\"name '_X' is not defined\""


def _ev(seconds: int, novel: bool = False, level: str = "ERROR") -> Event:
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return Event(id=f"e{seconds}", ts=f"{h:02d}:{m:02d}:{s:02d}",
                 service="process_event", level=level, text_redacted=LINE,
                 template_id="T-err", is_novel=novel)


def _recur(signals):
    return [s for s in signals if s.detector == "Recurrence"]


def test_a_known_error_returning_after_quiet_fires():
    engine = DetectionEngine(service="paideia")
    engine.observe(_ev(55200, novel=True))            # 15:20, first time
    back = engine.observe(_ev(55200 + 12 * 60))        # 15:32, back after 12m
    assert len(_recur(back)) == 1, back
    assert _recur(back)[0].severity == "P2"


def test_repeats_inside_the_quiet_window_do_not_fire():
    engine = DetectionEngine(service="paideia")
    engine.observe(_ev(55200, novel=True))
    for n in range(1, 5):                              # every minute
        assert not _recur(engine.observe(_ev(55200 + n * 60)))


def test_info_lines_coming_back_are_not_recurrences():
    engine = DetectionEngine(service="paideia")
    engine.observe(_ev(55200, novel=True, level="INFO"))
    assert not _recur(engine.observe(_ev(55200 + 3600, level="INFO")))


# -- incidents: which recurrences reopen, which open a new story -------------

from atandra.contracts.events import Signal  # noqa: E402
from atandra.l6_correlation.incidents import IncidentManager, error_key  # noqa: E402


def _sig(n: int, name: str, ts: str = "05:22:43") -> Signal:
    line = (f'ERROR process_event  llm.call trace_id=01a27827-303d-7b6b-8c5b-{n:012x} '
            f'error="name \'{name}\' is not defined" in 2ms')
    return Signal(id=f"S-{n}", detector="Recurrence", service="process_event",
                  metric="error_returned", observed=1, baseline=0, ratio=1,
                  started_at=ts, severity="P2", trace_id=f"t{n}",
                  template_id="T-nameerror", evidence=[line])


def test_the_concrete_error_ignores_ids_and_numbers():
    a, b = _sig(1, "context"), _sig(2, "context")
    assert error_key(a) == error_key(b) == "name 'context' is not defined"
    assert error_key(_sig(3, "_ALLOWED_CRM_FIELD")) != error_key(a)


def test_a_different_bug_behind_the_same_template_opens_a_new_incident():
    """The drill merged yesterday's `_ALLOWED_CRM_FIELD` typo and today's
    `context` break into one incident: one template, two bugs."""
    manager = IncidentManager()
    first = manager.observe(_sig(1, "_ALLOWED_CRM_FIELD"), 1000.0)
    manager.settle(1000.0 + 3600)                      # long resolved
    second = manager.observe(_sig(2, "context"), 1000.0 + 7200)
    assert second is not None and second.id != first.id


def test_the_same_bug_returning_still_reopens_its_incident():
    manager = IncidentManager()
    first = manager.observe(_sig(1, "context"), 1000.0)
    manager.settle(1000.0 + 3600)
    again = manager.observe(_sig(2, "context"), 1000.0 + 7200)
    assert again is first and first.status != "resolved"


def test_coming_back_after_a_fix_is_a_new_incident():
    manager = IncidentManager()
    first = manager.observe(_sig(1, "context"), 1000.0)
    first.fixed = True
    manager.settle(1000.0 + 3600)
    again = manager.observe(_sig(2, "context"), 1000.0 + 7200)
    assert again is not None and again.id != first.id


# -- live sources age incidents on the real clock ----------------------------

import time as _time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from atandra.server import AtandraApp  # noqa: E402


def _app(last_now, provider="paideia"):
    detect = SimpleNamespace(last_now=last_now, _day_offset=0.0)
    return SimpleNamespace(pipeline=SimpleNamespace(detect=detect), provider_source=provider)


def _at(hh, mm, ss, monkeypatch):
    monkeypatch.setattr(_time, "gmtime", lambda *a: _time.struct_time((2026, 12, 15, hh, mm, ss, 0, 349, 0)))


def test_a_quiet_live_source_still_lets_incidents_resolve(monkeypatch):
    """The fix worked, Paideia went quiet, and no event arrived to move the
    stream clock - so the incident said "open" indefinitely."""
    _at(6, 20, 0, monkeypatch)
    last_event = 6 * 3600 + 10 * 60 + 40           # 06:10:40
    assert AtandraApp._settle_clock(_app(last_event)) == 6 * 3600 + 20 * 60


def test_a_replayed_file_keeps_its_own_clock(monkeypatch):
    _at(6, 20, 0, monkeypatch)
    assert AtandraApp._settle_clock(_app(3600.0, provider="")) == 3600.0


def test_the_real_clock_never_moves_time_backwards_or_days_ahead(monkeypatch):
    _at(6, 0, 0, monkeypatch)
    assert AtandraApp._settle_clock(_app(6 * 3600 + 30.0)) == 6 * 3600 + 30.0    # ours is behind
    _at(23, 0, 0, monkeypatch)
    assert AtandraApp._settle_clock(_app(1 * 3600.0)) == 1 * 3600.0              # 22h ahead: not trusted
