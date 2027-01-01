"""Connector events carry full ISO instants, not a bare clock. The detectors
read only "10:00:01", so every connector-backed source had no time at all and
the time-based detectors stayed silent whatever happened."""

from datetime import datetime, timedelta, timezone

from atandra.contracts.events import Event
from atandra.l5_detection.detectors import DetectionEngine, _seconds


def test_a_full_instant_is_read_in_every_shape_connectors_send():
    assert _seconds("2026-09-29T10:12:04Z") == datetime(2026, 9, 29, 10, 12, 4, tzinfo=timezone.utc).timestamp()
    # Nanoseconds (more digits than Python parses) and an offset.
    assert _seconds("2026-09-29T10:12:04.640311808Z") is not None
    assert _seconds("2026-09-29T15:42:04+05:30") == _seconds("2026-09-29T10:12:04Z")


def test_a_clock_is_still_read_as_before():
    assert _seconds("10:00:01") == 36001.0
    assert _seconds("19:02") == 68520.0
    assert _seconds("") is None and _seconds("not a time") is None


def test_an_instant_crossing_midnight_moves_forward():
    assert _seconds("2026-09-30T00:00:05Z") - _seconds("2026-09-29T23:59:58Z") == 7.0


def _event(i: int, when: datetime) -> Event:
    return Event(id=f"e{i}", ts=when.strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z",
                 service="api", level="INFO", text_redacted="heartbeat ok", template_id="T-1")


def test_a_silence_in_a_connector_stream_is_detected():
    engine = DetectionEngine()
    start = datetime(2026, 9, 29, 10, 0, tzinfo=timezone.utc)
    for i in range(80):                       # steady: one line a second
        engine.observe(_event(i, start + timedelta(seconds=i)))
    assert engine.last_now is not None, "the stream has no time"
    resumed = engine.observe(_event(81, start + timedelta(seconds=79 + 600)))
    assert [s.detector for s in resumed] == ["SilenceDetector"]
    assert resumed[0].observed == 600.0
