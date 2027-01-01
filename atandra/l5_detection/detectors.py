"""C8 - the detection engine.

Decide, cheaply and deterministically, whether something deserves attention.
Nothing above this layer runs until this layer says so.

Every detector here is arithmetic - counting, ratios, medians. Rules P1/P2:
if any part of detection calls a model, that part is misplaced. The LLM enters
at the reasoning layer (C10) to EXPLAIN what these detectors found, never to
find it. That split is why detection costs nothing at rest and fires the same
way on the same input every time.

Detectors implemented (the doc's catalogue, the subset a single log stream
supports):

  NoveltyDetector  a template never seen before - no baseline, no model, and
                   the cheapest high-value signal in the platform
  RateSpike        a template's rate versus its own history, with hysteresis
  RateDrop         a steady template that has stopped appearing
  LatencyShift     a duration versus that operation's own history (reuses the
                   proven statistics in app.core.baselines)
  SilenceDetector  a whole service going quiet mid-stream
  ErrorRatio       the share of error-like events (ERROR level, or 5xx status
                   classes) against the stream's own historical share
  CostAnomaly      tokens (or any cost unit) per unit of work, against the
                   same work's own history - the failure that shows up on the
                   bill rather than in an error
  CostAnomaly      tokens (or any cost unit) per unit of work, against the
                   same work's own history - the failure that shows up on the
                   bill rather than in an error
  CostAnomaly      tokens (or any cost unit) per unit of work, against the
                   same work's own history - the failure that shows up on the
                   bill rather than in an error
  CostAnomaly      tokens (or any cost unit) per unit of work, against the
                   same work's own history - the failure that shows up on the
                   bill rather than in an error
  ErrorRatio       the share of error-like events (ERROR level, or 5xx status
                   classes) against the stream's own historical share
  ErrorRatio       the share of error-like events (ERROR level, or 5xx status
                   classes) against the stream's own historical share
  ErrorRatio       the share of error-like events (ERROR level, or 5xx status
                   classes) against the stream's own historical share
  ErrorRatio       the share of error-like events (ERROR level, or 5xx status
                   classes) against the stream's own historical share

Not implemented yet, honestly: CardinalityShift needs per-entity fields;
seasonal (hour-of-day) baselines need dated timestamps, which this format
family does not carry. ConformanceRate is emitted by C7's enforce mode.

Suppression (the doc's SuppressionRules): templates in `suppressed` are
invisible to every detector - the mute switch that keeps a known-noisy line
from training people to ignore the whole tool.
"""

from __future__ import annotations

import os

import itertools
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from statistics import median

from app.core.baselines import Baselines

from atandra.contracts.events import Event, Signal


# Cost as real code logs it. The unit is whatever the app counts - tokens
# here, but credits or units read the same way.
# What the tokens were spent ON. Without this, one node's prompt growth hides
# inside another's normal spend.




# Cost as real code logs it. The unit is whatever the app counts - tokens
# here, but credits or units read the same way.
# What the tokens were spent ON. Without this, one node's prompt growth hides
# inside another's normal spend.




# Cost as real code logs it. The unit is whatever the app counts - tokens
# here, but credits or units read the same way.
# What the tokens were spent ON. Without this, one node's prompt growth hides
# inside another's normal spend.




# Cost as real code logs it. The unit is whatever the app counts - tokens
# here, but credits or units read the same way.
_COST_PATTERNS = (
    re.compile(r"\b(?:total_tokens|tokens_total|total_cost)[=:\s]+(\d+(?:\.\d+)?)", re.I),
    re.compile(r"\b(?:prompt|input)_tokens[=:\s]+(\d+(?:\.\d+)?)", re.I),
    re.compile(r"\b(?:completion|output)_tokens[=:\s]+(\d+(?:\.\d+)?)", re.I),
    re.compile(r"\btokens[=:\s]+(\d+(?:\.\d+)?)", re.I),
    re.compile(r"\busage[=:\s]+(\d+(?:\.\d+)?)", re.I),
)
# What the tokens were spent ON. Without this, one node's prompt growth hides
# inside another's normal spend.
# Readable names for the patterns above, in the same order.
_COST_KINDS = ("total", "input", "output", "tokens", "usage")
_COST_LABEL = re.compile(r"\b(?:node|step|operation|op|model)[=:]\s*([\w.\-/]+)", re.I)

# A Python traceback frame. The frames are the only part of an exception that
# names a FILE and a LINE, which is exactly what the code mapper needs.
_TRACEBACK_FRAME = re.compile(r'File "([^"]+)", line (\d+)')
# Frames inside a virtualenv or the stdlib belong to somebody else's code; a
# fix proposal has to land in the project's own source, so those are dropped.
# Third-party code is not the user's system: a pydantic deprecation warning
# from site-packages once opened an incident and ranked ABOVE a genuine
# failure. One useless card above a real one teaches people to ignore the
# list, which costs more than the missed signal ever would. Covers Python,
# Node, Ruby, Go, Java and Rust vendor trees - the claim is "any project", so
# the filter cannot be Python-only.
_VENDOR_PATH = re.compile(
    r"/(?:site-packages|dist-packages|venv|\.venv|lib/python[\d.]+"
    r"|node_modules|bower_components|vendor/bundle|\.bundle"
    r"|\.cargo/registry|go/pkg/mod|\.m2/repository|\.gradle/caches)/")
# Enough frames to reach the project's own call site without pasting a whole
# 40-line traceback into an incident a human has to read.
_MAX_FRAMES = 3


def _evidence_from(event: Event, limit: int = 160) -> list[str]:
    """The headline, plus any traceback frames naming the project's own code.

    Detection used to keep only `.splitlines()[0]`. For a Python traceback that
    headline is the framework's generic wrapper ("Exception in ASGI
    application") - text that appears in no source file - so the code mapper
    searched for boilerplate, found nothing, and Propose fix correctly but
    uselessly reported "no evidence line maps to source". The frames naming
    the real file and line were sitting in the same event, already captured by
    the normalizer, and were thrown away one step before the mapper ran.
    """
    text = event.text_redacted or ""
    lines = text.splitlines()
    evidence = [lines[0][:limit]] if lines else []
    if len(lines) < 2:
        return evidence

    own_frames = [
        line.strip()[:limit]
        for line in lines[1:]
        if _TRACEBACK_FRAME.search(line) and not _VENDOR_PATH.search(line)
    ]
    # The deepest frames are the ones closest to the raise, so keep the tail.
    evidence.extend(own_frames[-_MAX_FRAMES:])
    return evidence


def _extract_cost(message: str) -> tuple[str, float] | None:
    if not message:
        return None
    for pattern in _COST_PATTERNS:
        match = pattern.search(message)
        if match:
            # The first label that names WORK. A number is a counter, not
            # work: "step=29" made every LangGraph step its own one-sample
            # history, so nothing could ever be compared.
            label = next((m.group(1).lower() for m in _COST_LABEL.finditer(message)
                          if not m.group(1).isdigit()), "overall")
            # The key names WHICH count this is, so input and output token
            # histories never average together.
            return f"{label}:{_COST_KINDS[_COST_PATTERNS.index(pattern)]}", float(match.group(1))
    return None


def _seconds(ts: str) -> float | None:
    """'19:02:09' -> seconds since midnight. None when there is no timestamp -
    a detector must never invent a time.

    A connector hands over a full ISO instant ("2026-09-29T10:12:04.640311808Z")
    instead of a clock. Splitting that on ":" never gave numbers, so for every
    connector-backed source each event had no time and the time-based
    detectors (silence, rate, hysteresis) never ran. An instant becomes epoch
    seconds: one source always sends one shape, and an instant needs no
    midnight correction because it carries its date."""
    text = ts.strip()
    if "T" in text and "-" in text[:11]:
        iso = re.sub(r"(\.\d{6})\d+", r"\1", text.replace("Z", "+00:00"))
        try:
            return datetime.fromisoformat(iso).timestamp()
        except ValueError:
            return None
    parts = text.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        numbers = [float(p) for p in parts]
    except ValueError:
        return None
    if len(numbers) == 2:
        numbers.append(0.0)
    hours, minutes, secs = numbers
    return hours * 3600 + minutes * 60 + secs


class HysteresisGate:
    """The four-parameter threshold the doc insists on.

    Fire only after the condition has held for `sustain_s`; clear only after
    it has been below a LOWER bar for `clear_sustain_s`. Without this, one
    metric hovering at the line produces forty pages - the doc's flapping
    example is FIRE/CLEAR forty times in ninety seconds.
    """

    def __init__(self, sustain_s: float = 20.0, clear_sustain_s: float = 60.0) -> None:
        self.sustain_s = sustain_s
        self.clear_sustain_s = clear_sustain_s
        self.firing = False
        self._breach_since: float | None = None
        self._clear_since: float | None = None

    def update(self, now: float, above_fire: bool, below_clear: bool) -> str | None:
        """Returns "fire" or "clear" on a state change, else None."""
        if not self.firing:
            if above_fire:
                if self._breach_since is None:
                    self._breach_since = now
                if now - self._breach_since >= self.sustain_s:
                    self.firing = True
                    self._clear_since = None
                    return "fire"
            else:
                self._breach_since = None
        else:
            if below_clear:
                if self._clear_since is None:
                    self._clear_since = now
                if now - self._clear_since >= self.clear_sustain_s:
                    self.firing = False
                    self._breach_since = None
                    return "clear"
            else:
                self._clear_since = None
        return None


@dataclass
class _TemplateTrack:
    """One template's rate bookkeeping."""

    first_seen: float
    last_seen: float
    total: int = 0
    window: deque = field(default_factory=deque)  # event times in the last 60s
    gate: HysteresisGate = field(default_factory=HysteresisGate)
    dropped: bool = False
    recent: deque = field(default_factory=lambda: deque(maxlen=3))  # evidence


class DetectionEngine:
    """All detectors over one project's event stream. Free at rest."""

    WINDOW_S = 60.0
    # A rate comparison against under 5 minutes of history is an anecdote.
    MIN_HISTORY_S = 300.0
    SPIKE_RATIO = 8.0
    SPIKE_CLEAR_RATIO = 2.0
    SPIKE_MIN_EVENTS = 5
    DROP_FACTOR = 5.0
    DROP_MIN_RATE = 0.5      # per minute; rarer templates have no rhythm to lose
    DROP_MIN_EVENTS = 10
    # Every template is novel on a cold start. INFO novelty is suppressed until
    # this many events have passed; ERROR/WARN novelty always matters.
    NOVELTY_WARMUP_EVENTS = 100
    SILENCE_MIN_GAPS = 50
    SILENCE_FACTOR = 10.0
    SILENCE_MIN_S = 120.0
    LATENCY_COOLDOWN_S = 60.0
    COST_MIN_SAMPLES = 8      # below this a "usual cost" is an anecdote
    COST_RATIO = 2.5          # a 2.5x jump in tokens for the same work
    COST_COOLDOWN_S = 120.0
    ERR_MIN_HISTORY = 100      # events before an error share means anything
    ERR_MIN_WINDOW = 8
    ERR_RATIO = 4.0
    ERR_FLOOR = 0.30           # never fire under 30% errors regardless of baseline
    # An error that was seen before, went quiet, and is back. Matches the
    # incident manager's quiet-to-resolve time: once its incident has closed,
    # the same error returning is a new problem, not old news.
    RECUR_QUIET_S = float(os.environ.get("ATANDRA_RESOLVE_QUIET_S", "600"))

    def __init__(self, service: str = "") -> None:
        self.service = service
        self.signals: list[Signal] = []
        self._ids = itertools.count(1)
        self._tracks: dict[str, _TemplateTrack] = {}
        self._latency = Baselines()          # deterministic duration statistics
        self._latency_last_fire: dict[str, float] = {}
        self._gaps: deque = deque(maxlen=200)
        self._last_event_at: float | None = None
        self._last_trace = ""
        # The longest quiet already reported for this service: the bar a new
        # one must clear to be worth saying again.
        self._longest_quiet: float = 0.0
        self._events_seen = 0
        self._day_offset = 0.0
        # C8 SuppressionRules: template ids muted by the operator.
        self.suppressed: set[str] = set()
        self._err_window: deque = deque()
        self._err_totals = [0, 0]           # events, errors (lifetime)
        self._err_gate = HysteresisGate(sustain_s=20.0, clear_sustain_s=60.0)
        # Holds a few recent error lines as evidence. Sized for several
        # traceback frames per error (see _evidence_from) rather than one line
        # each, so one exception cannot evict every other error beside it.
        self._err_recent: deque = deque(maxlen=12)
        # cost history per unit of work: {label: [tokens, ...]}
        self._cost: dict[str, deque] = {}
        self._cost_last_fire: dict[str, float] = {}

    @property
    def last_now(self) -> float | None:
        """Log time as the detectors last saw it.

        Everything downstream ages on the STREAM's clock, not the wall
        clock - an incident in a replayed file must settle on the file's
        own timeline, or a five-minute-old log resolves nothing.
        """
        return self._last_event_at

    # -- the one entry point -------------------------------------------------

    def observe(self, event: Event) -> list[Signal]:
        self._events_seen += 1
        emitted: list[Signal] = []

        now = _seconds(event.ts)
        clock_jumped = False
        if now is not None:
            now += self._day_offset
            if self._last_event_at is not None and now + 60 < self._last_event_at:
                # Time went backwards: midnight rollover, or the file spans a
                # restart days later. Either way the rhythm before the jump
                # says nothing about the rhythm after it - reset, don't fire.
                self._day_offset += 86400
                now += 86400
                self._gaps.clear()
                for track in self._tracks.values():
                    track.window.clear()
                clock_jumped = True

        if event.template_id in self.suppressed:
            # Muted: it still marks the stream as alive (silence must not fire
            # because the only chatty template was muted), but no detector
            # may speak about it.
            if now is not None:
                self._last_event_at = now
            return []

        emitted += self._novelty(event)
        if now is not None:
            if not clock_jumped:
                emitted += self._silence(event, now)
            emitted += self._recurrence(event, now)
            emitted += self._rates(event, now)
            emitted += self._latency_shift(event, now)
            emitted += self._error_ratio(event, now)
            emitted += self._cost_anomaly(event, now)
            self._last_event_at = now

        self.signals.extend(emitted)
        return emitted

    @staticmethod
    def _error_like(event: Event) -> bool:
        if event.level in ("ERROR", "CRITICAL"):
            return True
        return "sc5xx" in str(event.fields.get("template_pattern", ""))




    def _cost_anomaly(self, event: Event, now: float) -> list[Signal]:
        """Tokens per unit of work, against that work's own history.

        Deliberately not a spend threshold: "$40 today" means nothing without
        knowing what it bought. A prompt that silently doubles, or a retry
        loop re-asking the model, shows up here as the same work costing more
        - and nowhere else, because nothing errors.
        """
        line = event.text_redacted.splitlines()[0]
        found = _extract_cost(line)
        if not found:
            return []
        label, amount = found
        # Per service: one project holds several kinds of work, and a chatbot
        # answer (two model calls) was judged against summary jobs (one) -
        # 3x "too expensive" on its first run, with no history of its own.
        label = f"{event.service or 'unknown'} {label}"
        history = self._cost.setdefault(label, deque(maxlen=200))

        finding = None
        if len(history) >= self.COST_MIN_SAMPLES:
            ordered = sorted(history)
            usual = ordered[len(ordered) // 2]
            last = self._cost_last_fire.get(label)
            if usual > 0 and amount >= usual * self.COST_RATIO \
                    and (last is None or now - last >= self.COST_COOLDOWN_S):
                self._cost_last_fire[label] = now
                finding = self._signal(
                    detector="CostAnomaly", metric=f"{label} tokens",
                    observed=round(amount, 1), baseline=round(usual, 1),
                    ratio=round(amount / usual, 1), severity="P3", event=event)
        # Compare BEFORE recording, so a spike is measured against prior
        # history rather than against a baseline it has already shifted.
        history.append(amount)
        return [finding] if finding else []

    def _error_ratio(self, event: Event, now: float) -> list[Signal]:
        """The doc's ErrorRatio, generalised: error-LIKE events (ERROR level,
        or the sc5xx status class - which is how an access log says "error"
        at INFO level) as a share of the stream, against its own history."""
        is_error = self._error_like(event)
        baseline_events, baseline_errors = self._err_totals
        self._err_totals[0] += 1
        self._err_totals[1] += 1 if is_error else 0
        if is_error:
            self._err_recent.extend(_evidence_from(event))

        self._err_window.append((now, is_error))
        while self._err_window and now - self._err_window[0][0] > self.WINDOW_S:
            self._err_window.popleft()

        if baseline_events < self.ERR_MIN_HISTORY:
            return []
        window_total = len(self._err_window)
        window_errors = sum(1 for _, err in self._err_window if err)
        share = window_errors / max(window_total, 1)
        baseline_share = baseline_errors / max(baseline_events, 1)
        above = (window_total >= self.ERR_MIN_WINDOW
                 and share >= max(self.ERR_FLOOR,
                                  self.ERR_RATIO * baseline_share))
        below = share <= max(0.05, baseline_share * 1.5)
        if self._err_gate.update(now, above, below) != "fire":
            return []
        return [self._signal(
            detector="ErrorRatio", metric="error_share",
            observed=round(share, 2), baseline=round(baseline_share, 3),
            ratio=round(share / max(baseline_share, 0.001), 1),
            severity="P2", event=event,
            evidence=list(self._err_recent),
            sustained_s=self._err_gate.sustain_s,
        )]

    # -- detectors -----------------------------------------------------------

    def _novelty(self, event: Event) -> list[Signal]:
        if not event.is_novel or not event.template_id:
            return []
        is_error = event.level in {"ERROR", "WARN", "WARNING", "CRITICAL"}
        if not is_error and self._events_seen <= self.NOVELTY_WARMUP_EVENTS:
            return []
        return [self._signal(
            detector="NoveltyDetector",
            metric="first_occurrence",
            observed=1.0, baseline=0.0, ratio=0.0,
            severity="P2" if is_error else "P4",
            event=event,
        )]

    def _recurrence(self, event: Event, now: float) -> list[Signal]:
        """A known error back after a quiet spell.

        Novelty fires once per template, ever - so a bug that recurred after
        its incident resolved (or after a restart replayed it from history)
        raised nothing: the error was real and live, and Atandra was silent.
        Must run before _rates, which moves last_seen to now.
        """
        if event.is_novel or event.level not in ("ERROR", "CRITICAL"):
            return []
        track = self._tracks.get(event.template_id)
        if track is None or now - track.last_seen < self.RECUR_QUIET_S:
            return []
        quiet = now - track.last_seen
        return [self._signal(
            detector="Recurrence",
            metric="error_returned",
            observed=round(quiet, 0), baseline=self.RECUR_QUIET_S,
            ratio=round(quiet / self.RECUR_QUIET_S, 1),
            severity="P2", event=event,
            evidence=_evidence_from(event),
        )]

    def _rates(self, event: Event, now: float) -> list[Signal]:
        emitted: list[Signal] = []
        track = self._tracks.get(event.template_id)
        if track is None:
            track = _TemplateTrack(first_seen=now, last_seen=now)
            self._tracks[event.template_id] = track
        track.total += 1
        track.last_seen = now
        track.dropped = False
        # One entry per OCCURRENCE (the deque keeps the last few as examples),
        # but each entry carries its own traceback frames so the code mapper
        # can reach the project's source from any of them.
        track.recent.append("\n".join(_evidence_from(event)))
        track.window.append(now)
        while track.window and now - track.window[0] > self.WINDOW_S:
            track.window.popleft()

        # --- RateSpike: this minute against the template's own history.
        history_s = now - track.first_seen
        if history_s >= self.MIN_HISTORY_S:
            completed = track.total - len(track.window)
            baseline_per_min = completed / max((history_s - self.WINDOW_S) / 60.0, 1.0)
            rate_now = float(len(track.window))
            above = (rate_now >= self.SPIKE_MIN_EVENTS
                     and rate_now >= self.SPIKE_RATIO * max(baseline_per_min, 0.1))
            below = rate_now <= self.SPIKE_CLEAR_RATIO * max(baseline_per_min, 0.1)
            change = track.gate.update(now, above, below)
            if change == "fire":
                emitted.append(self._signal(
                    detector="RateSpike",
                    metric="events_per_min",
                    observed=rate_now,
                    baseline=round(baseline_per_min, 2),
                    ratio=round(rate_now / max(baseline_per_min, 0.1), 1),
                    severity="P2",
                    event=event,
                    evidence=list(track.recent),
                    sustained_s=track.gate.sustain_s,
                ))

        # --- RateDrop: steady templates that have gone missing. Checked from
        # OTHER events' arrivals, because a stopped template emits nothing.
        for template_id, other in self._tracks.items():
            if template_id == event.template_id or other.dropped:
                continue
            active_min = (other.last_seen - other.first_seen) / 60.0
            if other.total < self.DROP_MIN_EVENTS or active_min < 5.0:
                continue
            rate = other.total / active_min
            if rate < self.DROP_MIN_RATE:
                continue
            expected_gap = 60.0 / rate
            gap = now - other.last_seen
            if gap >= max(self.DROP_FACTOR * expected_gap, 60.0):
                other.dropped = True
                emitted.append(self._signal(
                    detector="RateDrop",
                    metric="silence_gap_s",
                    observed=round(gap, 1),
                    baseline=round(expected_gap, 1),
                    ratio=round(gap / expected_gap, 1),
                    severity="P3",
                    event=event,
                    template_id=template_id,
                    evidence=list(other.recent),
                ))
        return emitted

    def _latency_shift(self, event: Event, now: float) -> list[Signal]:
        line = event.text_redacted.splitlines()[0]
        early = self._early_latency(event.service or self.service, line)
        finding = self._latency.observe(event.service or self.service, line, event.ts) or early
        if not finding:
            return []
        operation = finding["operation"]
        last = self._latency_last_fire.get(operation)
        if last is not None and now - last < self.LATENCY_COOLDOWN_S:
            return []
        self._latency_last_fire[operation] = now
        return [self._signal(
            detector="LatencyShift",
            metric=f"{operation} ms",
            observed=finding["value_ms"],
            baseline=finding["median_ms"],
            ratio=finding["ratio"],
            severity="P3",
            event=event,
        )]

    # A low-volume service - a chatbot used a few times an hour - may never
    # reach the ten samples a latency judgement normally needs before the day
    # it matters: a 2-minute answer against a usual 20 s went unreported.
    # With fewer samples the bar is higher: 5x instead of 3x.
    EARLY_LATENCY_SAMPLES = 5
    EARLY_LATENCY_RATIO = 5.0

    def _early_latency(self, component: str, line: str) -> dict | None:
        from app.core.baselines import MIN_SAMPLES, extract_duration
        found = extract_duration(line)
        if not found:
            return None
        operation, value = found
        history = self._latency._by_key.get((component, operation))
        count = len(history.samples) if history is not None else 0
        if not (self.EARLY_LATENCY_SAMPLES <= count < MIN_SAMPLES):
            return None
        usual = median(history.samples)
        if usual <= 0 or value < usual * self.EARLY_LATENCY_RATIO:
            return None
        return {"kind": "spike", "component": component, "operation": operation,
                "value_ms": round(value, 1), "median_ms": round(usual, 1),
                "ratio": round(value / usual, 1), "samples": count}

    def _usual_quiet(self) -> float:
        """The LONG gap this stream routinely has: the 90th percentile.

        The median was the bar, and in a stream where jobs overlap - two
        summary runs in the same second, a chatbot's lines interleaved with
        the event that called it - most gaps are near zero, so the median was
        2 s and every scheduled pause read as an outage. The quiet a stream
        regularly takes is its rhythm; a silence is one far beyond that.
        """
        ordered = sorted(self._gaps)
        return ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))] if ordered else 0.0

    def _silence(self, event: Event, now: float) -> list[Signal]:
        emitted: list[Signal] = []
        # Gaps BETWEEN runs, not between the lines of one run. Learned from
        # lines, a job that logs three lines in six seconds every twenty
        # minutes had a "normal" quiet of 5 s and its own schedule read as a
        # silence. Lines carrying no run id keep the line-to-line rhythm.
        previous_trace, self._last_trace = self._last_trace, event.trace_id
        if event.trace_id and event.trace_id == previous_trace:
            return emitted
        if self._last_event_at is not None:
            gap = now - self._last_event_at
            # The bar is the longest quiet this service has ALREADY shown.
            # Judged against the median alone, a call-based service that is
            # normally idle between calls fired on every routine gap - ten
            # alarms in one file - because the median gap is ~1s and any pause
            # beats it. A quiet no longer than one already reported is this
            # service's rhythm, not an outage.
            usual = self._usual_quiet()
            if (len(self._gaps) >= self.SILENCE_MIN_GAPS
                    and gap >= max(self.SILENCE_FACTOR * usual,
                                   self.SILENCE_MIN_S,
                                   self._longest_quiet * 1.05)):
                self._longest_quiet = max(self._longest_quiet, gap)
                # Detected retrospectively, when the stream resumes: a silent
                # source emits nothing to detect WITH. The absence of logs is
                # a signal; naive systems read it as health.
                emitted.append(self._signal(
                    detector="SilenceDetector",
                    metric="silence_gap_s",
                    observed=round(gap, 1),
                    baseline=round(usual, 2),
                    ratio=round(gap / max(usual, 0.01), 1),
                    severity="P3",
                    event=event,
                ))
            if gap >= 0:
                self._gaps.append(gap)
        return emitted

    # -- plumbing ------------------------------------------------------------

    def _signal(self, *, detector: str, metric: str, observed: float,
                baseline: float, ratio: float, severity: str, event: Event,
                template_id: str = "", evidence: list[str] | None = None,
                sustained_s: float = 0.0) -> Signal:
        return Signal(
            id=f"S-{next(self._ids)}",
            detector=detector,
            service=event.service or self.service,
            metric=metric,
            observed=observed,
            baseline=baseline,
            ratio=ratio,
            started_at=event.ts,
            sustained_s=sustained_s,
            severity=severity,
            trace_id=event.trace_id,
            template_id=template_id or event.template_id,
            evidence=evidence if evidence is not None
                     else _evidence_from(event),
        )
