"""Phase 7 verification - the moat: did each run actually achieve anything?

    python3 -m atandra.demo.conformance [logfile] [--no-llm] [--use-saved-spec]

Mines the flow spec from the project's own traces, has the FlowSynthesizer
model mark which steps are the run's PURPOSE (C6's only model step - exactly
one call, skipped with --no-llm), then gives every trace a verdict. The case
this exists for: a run that completed cleanly - no errors, normal teardown,
green on every dashboard - and achieved nothing.

--use-saved-spec reads the spec already on disk instead of re-mining and
re-marking it. Without it a human's `critical` edits are overwritten on every
run, so the demo could invite you to edit the spec file and then ignore what
you wrote. Marking the purpose step is the human's call (see flowspec.py), and
a demo that discards it cannot show that.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.config import load_env  # noqa: E402
load_env()

from atandra.l4_understanding.conformance import ConformanceEngine  # noqa: E402
from atandra.l4_understanding.flowspec import FlowMiner, FlowSpec, synthesize_critical  # noqa: E402
from atandra.l7_reasoning.governance import Budget  # noqa: E402
from atandra.l7_reasoning.router import ModelRouter  # noqa: E402
from atandra.pipeline import Pipeline  # noqa: E402
from atandra.l3_storage.store import ATANDRA_HOME  # noqa: E402

# A demo with no argument uses ATANDRA_DEMO_LOG - a product has no
# business hardcoding one machine's paths.
DEFAULT_LOG = os.environ.get("ATANDRA_DEMO_LOG", "")
VERDICT_ORDER = {"failed": 0, "hollow": 1, "degraded": 2, "achieved": 3, "unknown": 4}


def rule(title: str) -> None:
    print(f"\n{'-' * 74}\n{title}\n{'-' * 74}")


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    use_llm = "--no-llm" not in argv
    use_saved = "--use-saved-spec" in argv
    path = Path(args[0]) if args else Path(DEFAULT_LOG)
    # A FILE, not just something that exists. DEFAULT_LOG is empty unless
    # ATANDRA_DEMO_LOG is set, and Path("") is ".", which exists - so running
    # any demo with no argument passed this check and then died on
    # IsADirectoryError deep in the collector.
    if not path.is_file():
        if not str(path) or str(path) == ".":
            print(
                "Usage: python3 -m atandra.demo.conformance <logfile>\n"
                "   or: ATANDRA_DEMO_LOG=/path/to/app.log "
                "python3 -m atandra.demo.conformance\n\n"
                "No log file given. Make one with:\n"
                "  python3 demo/log_generator.py --scenario mixed "
                "--count 120 --file /tmp/demo.log --seed 7"
            )
        else:
            print(f"No such log file: {path}")
        return 1
    project = path.stem

    pipeline = Pipeline(project, path, store_root=tempfile.mkdtemp())
    pipeline.run_once()
    pipeline.drain()
    traces = pipeline.trace_index.traces()

    print("\nATANDRA PHASE 7 - flow conformance (C6+C7). The differentiator.")
    print(f"Source: {path}")

    saved_path = ATANDRA_HOME / "projects" / project / "flows" / f"{project}-call.json"
    reused = False
    if use_saved and saved_path.is_file():
        spec = FlowSpec.load(saved_path)
        reused = True
        rule("1. THE SPEC ALREADY ON DISK (--use-saved-spec, not re-mined)")
        print(f"  {saved_path}")
    else:
        rule("1. THE SPEC, MINED FROM THIS PROJECT'S OWN TRACES")
        spec = FlowMiner().mine(traces, name=f"{project}-call")
    print(f"  {spec.traces_mined} traces mined -> {len(spec.steps)} steps,"
          f" typical duration p50={spec.expected_duration_s.get('p50')}s"
          f" p95={spec.expected_duration_s.get('p95')}s")
    for step in spec.steps:
        flags = ("required" if step.required else "optional")
        print(f"    {step.presence:>4.0%}  {flags:8}  {step.label[:56]}")

    rule("2. MARKING THE PURPOSE STEPS (C6's only model call)")
    if reused:
        print("  --use-saved-spec: whatever the spec file says, kept as-is.")
    elif use_llm:
        router = ModelRouter(budget=Budget(max_calls=1, min_interval_s=0))
        print(f"  {synthesize_critical(spec, router)}")
    else:
        print("  --no-llm: critical flags left for a human to set in the spec file")
    for step in spec.steps:
        if step.critical:
            print(f"    CRITICAL ({step.critical_source}): {step.label[:56]}")

    if reused:
        print(f"\n  spec left untouched: {saved_path}")
    else:
        spec_path = spec.save(ATANDRA_HOME / "projects" / project / "flows")
        print(f"\n  spec saved, human-editable: {spec_path}")
        print("  edit `critical` there, then rerun with --use-saved-spec to"
              " judge against YOUR spec")

    rule("3. EVERY TRACE, JUDGED AGAINST THE SPEC")
    engine = ConformanceEngine(mode="shadow")
    reports = [engine.check(tid, events, spec)[0]
               for tid, events in traces.items() if len(events) >= 4]
    reports.sort(key=lambda r: (VERDICT_ORDER.get(r.verdict, 9), r.trace_id))
    counts: dict[str, int] = {}
    for report in reports:
        counts[report.verdict] = counts.get(report.verdict, 0) + 1
    print("  " + "   ".join(f"{v}: {n}" for v, n in sorted(counts.items())))
    print()
    for report in reports:
        when = traces[report.trace_id][0].ts
        # 8 chars fits a uuid prefix but SILENTLY MERGES ids that share one:
        # ORD-88409 and ORD-88422 both printed as "ORD-8842", so three hollow
        # orders looked like four and no id in the output could be grepped in
        # the raw log. An application's own ids are the readable ones - show
        # enough of them to be unique, and uuids are still distinct at 14.
        print(f"  {report.verdict.upper():9} {report.trace_id[:14]:14} @{when}"
              f"  ({report.duration_s:.0f}s)")
        print(f"            {report.reason[:70]}")

    hollow = [r for r in reports if r.verdict == "hollow"]
    if hollow:
        rule("4. WHY THIS MATTERS")
        print(f"  {len(hollow)} call(s) completed with zero errors and NORMAL teardown -")
        print("  green on every dashboard that exists - and achieved nothing. No")
        print("  error-based tool can see these; there is no exception to catch.")
        print("  Conformance sees them because it knows what a call is FOR.")

    rule("HOW TO CHECK THIS YOURSELF")
    print("  Pick a HOLLOW trace id and read its lines in the raw file:")
    print(f"    grep '<trace-id>' {path}")
    # Said in terms of the SPEC rather than one domain's vocabulary: this
    # printed "a greeting, a prompt, a hangup", which is a voice service's
    # words and means nothing to someone watching an order pipeline.
    print("  You should find its setup steps present and the steps marked")
    print("  critical absent - a run that completed without doing the work.")
    print("  Then edit the spec file above (mark steps critical/not) and")
    print("  rerun: the verdicts must follow YOUR spec, not the model's.")
    print("\n  Conformance ran in SHADOW mode: verdicts recorded, nothing paged.")
    print()
    pipeline.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
