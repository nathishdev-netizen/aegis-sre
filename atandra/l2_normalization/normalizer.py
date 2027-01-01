"""The C3 pipeline: fold, extract, redact, fingerprint, emit.

One raw line in, zero or one Event out. Zero, because a continuation line
(a traceback frame, a payload dump row) belongs to the event before it: one
exception is one event, and a twenty-line JSON dump is one event, not twenty.

Order inside the pipeline is load-bearing:

  fold        first - a dump's rows must join their parent before they are
              fingerprinted, or each row becomes its own junk template
  extract     timestamp, level, message (delegated to the proven v1 parser)
  redact      BEFORE storage and before fingerprinting - there is no second
              chance once a phone number is on disk
  fingerprint on redacted text, so a thousand distinct phone numbers do not
              produce a thousand distinct templates

The import direction is one-way by design: atandra reuses app.core.parser, but
nothing in app/ imports atandra - the existing agent stays provably unaffected.
"""

from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator

from app.core.parser import is_continuation, parse_log_line

from atandra.contracts.events import Event
from atandra.l2_normalization.fingerprint import Fingerprinter
from atandra.l2_normalization.redactor import Redactor

# A dump can be long, but an unbounded fold would let one malformed stream
# swallow the whole file into a single event.
MAX_CONTINUATION_LINES = 200

# Structured-log metadata keys: consumed by parsing (level, time) or already
# the message itself. Everything ELSE in a JSON log line is payload the v1
# parser used to throw away - unwrapping {"msg": ..., "reqId": ..., "durationMs":
# ...} to just the msg discarded the very fields correlation and baselines
# feed on. They are re-attached as key=value text, which turns every JSON log
# into logfmt - one downstream idiom instead of two.
_JSON_META_KEYS = {"level", "severity", "time", "timestamp", "ts", "@timestamp",
                   "msg", "message", "log", "logger", "name", "hostname", "pid", "v"}


_JSON_TIME_KEYS = ("timestamp", "@timestamp", "time", "ts", "datetime", "date")
_CLOCK = re.compile(r"(?:^|[T\s])(\d{1,2}):(\d{2}):(\d{2})")


def _json_time(raw_line: str) -> str:
    """The clock ("10:00:01") from a JSON line's own time field, or "".

    The v1 parser finds a time only at the START of a line, so a JSON line -
    {"timestamp": "2026-12-30T10:00:01Z", ...} - got none: every event of a
    JSON log had no time, and runs could not be timed or ordered. The clock
    is taken as written, the same as for a text line. A number is epoch
    seconds (or milliseconds), read as UTC."""
    stripped = raw_line.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return ""
    try:
        payload = json.loads(stripped)
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in _JSON_TIME_KEYS:
        value = payload.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 1e11 else value
            try:
                return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%H:%M:%S")
            except (OverflowError, OSError, ValueError):
                continue
        match = _CLOCK.search(str(value))
        if match:
            hours, minutes, secs = match.groups()
            return f"{int(hours):02d}:{minutes}:{secs}"
    return ""


def _flatten_json_fields(raw_line: str, parsed_message: str) -> str:
    stripped = raw_line.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return parsed_message
    try:
        payload = json.loads(stripped)
    except ValueError:
        return parsed_message
    if not isinstance(payload, dict):
        return parsed_message
    extras = [f"{key}={value}" for key, value in payload.items()
              if key.lower() not in _JSON_META_KEYS
              and not isinstance(value, (dict, list)) and value is not None]
    if not extras:
        return parsed_message
    return f"{parsed_message} {' '.join(extras)}".strip()


# Logger scaffolding ("INFO voice.tts:") that sits between the timestamp and the
# actual content in this format family.
_SCAFFOLD = re.compile(
    r"^\s*(?:INFO|WARN|WARNING|ERROR|DEBUG|TRACE|CRITICAL|FATAL|SUCCESS)\s+[\w.]+:\s*",
    re.I,
)

# Rows of a structured dump (a table printed row by row through the logger).
# Each row is a fully-formed log line with its own timestamp - so indentation
# folding never sees them - but a box-drawing prefix or a bare closing brace
# marks the CONTENT as a continuation of the entry above.
_DUMP_ROW = re.compile(r"^(?:[\u2500-\u257f]|[}\]],?$)")

# A top-left corner opens a dump: it is the dump's TITLE, so it starts the
# event the following rows fold into, rather than folding itself.
_DUMP_START = re.compile(r"^[\u250c\u256d]")


def _continues_previous(raw_line: str, parsed_message: str) -> bool:
    """Continuation by indentation (tracebacks) or by content (dump rows)."""
    if is_continuation(raw_line):
        return True
    content = _SCAFFOLD.sub("", parsed_message or "").strip()
    if _DUMP_START.match(content):
        return False
    return bool(content) and bool(_DUMP_ROW.match(content))


@dataclass
class _Pending:
    """An event under construction, still open to continuation lines."""

    parsed: dict
    extra_lines: list[str]
    service: str


class Normalizer:
    """Turns raw lines into redacted, fingerprinted Events.

    Stateful for one reason only: a line cannot be emitted until the next line
    proves it is not going to be continued. Call flush() at end of stream to
    release the final event.
    """

    def __init__(self, service: str = "", redactor: Redactor | None = None,
                 fingerprinter: Fingerprinter | None = None) -> None:
        self.service = service
        self.redactor = redactor or Redactor()
        self.fingerprinter = fingerprinter or Fingerprinter()
        self._pending: _Pending | None = None
        self._last_real_ts = ""
        self._ids = itertools.count(1)
        self.lines_in = 0
        self.events_out = 0

    # -- pipeline ------------------------------------------------------------

    def feed(self, raw_line: str, service: str = "",
             timestamp: str = "") -> Event | None:
        """Offer one raw line; returns the previous event if this line closed it.

        `timestamp` supplies the time for a line that does not carry one. A log
        FILE writes the time into the line; a connector returns it as a separate
        field, and discarding it left every provider-backed run with no time at
        all - "@ · 0s" on every verdict, and runs that could not be ordered.

        `service` overrides this normalizer's own name for THIS line. A file has
        one service, so it never needs it; a connector holds many, and stamping
        every record with the project name collapsed twelve systems into one -
        incidents read "service: test" (the connector) instead of payment-ms,
        and grouping, which keys on service, could no longer tell them apart.
        """
        if not raw_line.strip():
            return None
        self.lines_in += 1

        parsed = parse_log_line(raw_line.rstrip())
        parsed["message"] = _flatten_json_fields(raw_line, parsed["message"])
        # The v1 parser stamps wall-clock "now" on a line that carries no
        # timestamp - right for live tailing, but on a historical file it
        # fabricates a time that appears nowhere in the evidence. A timestamp
        # is real only if the line actually contains it; otherwise the line
        # inherits the last real one, like a reader would assume.
        if parsed["timestamp"] and parsed["timestamp"] not in raw_line:
            # The parser stamped a time the line does not actually contain.
            # The line's own JSON time field, else an explicit one from the
            # collector, beats both that invention and inheriting the
            # previous line's.
            own = _json_time(raw_line)
            parsed["timestamp"] = own or timestamp or self._last_real_ts
            if own:
                self._last_real_ts = own
        elif not parsed["timestamp"] and timestamp:
            parsed["timestamp"] = timestamp
            self._last_real_ts = timestamp
        else:
            self._last_real_ts = parsed["timestamp"]
        if self._pending is not None \
                and _continues_previous(raw_line, parsed["message"]) \
                and len(self._pending.extra_lines) < MAX_CONTINUATION_LINES:
            # Keep only the content: repeating the timestamp and logger name on
            # every folded row buries the values the row exists to show.
            content = _SCAFFOLD.sub("", parsed["message"] or raw_line.rstrip())
            self._pending.extra_lines.append(content)
            return None

        completed = self._finalize()
        self._pending = _Pending(parsed=parsed, extra_lines=[],
                                 service=service or self.service)
        return completed

    def flush(self) -> Event | None:
        """Release the last event once the stream is known to be over."""
        return self._finalize()

    def feed_all(self, raw_lines) -> Iterator[Event]:
        """Convenience for whole files: yields every completed event."""
        for raw_line in raw_lines:
            event = self.feed(raw_line)
            if event is not None:
                yield event
        final = self.flush()
        if final is not None:
            yield final

    # -- internals -----------------------------------------------------------

    def _finalize(self) -> Event | None:
        if self._pending is None:
            return None
        pending, self._pending = self._pending, None

        message = pending.parsed["message"] or pending.parsed["raw_line"]
        if pending.extra_lines:
            message = "\n".join([message, *pending.extra_lines])

        redaction = self.redactor.redact(message)

        # Fingerprint on the head line only: a template names the SHAPE of the
        # entry, and the head line is its shape - the folded body is detail
        # (frame paths, dump values) that varies per occurrence.
        head = redaction.text.splitlines()[0] if redaction.text else redaction.text
        match = self.fingerprinter.add(
            head,
            when=pending.parsed["timestamp"],
            service=pending.service,
        )

        self.events_out += 1
        fields = {"template_pattern": match.pattern}
        if pending.extra_lines:
            fields["folded_lines"] = len(pending.extra_lines)
        return Event(
            id=f"E-{next(self._ids)}",
            ts=pending.parsed["timestamp"],
            service=pending.service,
            level=pending.parsed["level"],
            text_redacted=redaction.text,
            template_id=match.template_id,
            redactions=redaction.counts,
            is_novel=match.is_novel,
            fields=fields,
        )
