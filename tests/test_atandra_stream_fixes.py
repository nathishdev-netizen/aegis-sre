"""What a day of watching a real Opik project (Paideia) showed was wrong.

Each test is named for the failure it saw: steps merged into one template,
a chatbot judged against summary jobs, a scheduled job read as an outage,
services fed out of time order, and runs lost after the laptop slept.
No network and no model.
"""

from __future__ import annotations

import shutil

import pytest
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from atandra.contracts.events import Event, RawRecord  # noqa: E402
from atandra.l2_normalization.fingerprint import Fingerprinter  # noqa: E402
from atandra.l5_detection.detectors import DetectionEngine  # noqa: E402


# -- templates -----------------------------------------------------------------

def test_each_langgraph_step_is_its_own_template():
    trace = "trace_id=01a25e68-8001-7a88-9d90-c8ff79e423f7 thread=lead:CRM-LEAD-2026-00220"
    steps = ["check_lead_capture", "check_in_scope", "first_vector_agent", "generate",
             "check_quality", "agent", "tools", "record_answer"]
    miner = Fingerprinter()
    ids = {miner.add(f"INFO  langgraph  {step} {trace} step={n} in {n * 7}ms").template_id
           for n, step in enumerate(steps, 1)}
    assert len(ids) == len(steps)
    # The same step in another run still lands on its template.
    again = miner.add(f"INFO  langgraph  generate {trace} step=99 in 12ms").template_id
    assert again in ids


def test_an_error_line_is_not_merged_into_the_normal_one():
    miner = Fingerprinter()
    ok = miner.add("INFO  summarize  llm.call trace_id=abc12345 error=none in 290ms").template_id
    bad = miner.add("ERROR summarize  llm.call trace_id=abc12345 error=none in 290ms").template_id
    assert ok != bad


def test_free_text_still_merges_its_variable_words():
    miner = Fingerprinter()
    ids = {miner.add(f"Retrying request to backend {name} after timeout").template_id
           for name in ("alpha", "beta", "gamma")}
    assert len(ids) == 1


# -- detectors -----------------------------------------------------------------

def event(ts: str, service: str, text: str, trace: str = "", level: str = "INFO") -> Event:
    return Event(id=f"{ts}-{trace}", ts=ts, service=service, level=level,
                 text_redacted=text, trace_id=trace)


def clock(seconds: float) -> str:
    seconds = int(seconds) % 86400
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def test_a_chatbot_is_not_judged_against_summary_jobs():
    engine = DetectionEngine(service="paideia")
    for n in range(12):
        engine.observe(event(clock(3600 + n * 1200), "summarize",
                             f"INFO summarize run.completed spans=5 tokens={3460 + n} status=ok",
                             trace=f"s{n}"))
    # Its first run: three times a summary's tokens, and no chatbot history yet.
    first = engine.observe(event(clock(20000), "langgraph",
                                 "INFO langgraph run.completed spans=14 tokens=10978 status=ok",
                                 trace="c0"))
    assert not [s for s in first if s.detector == "CostAnomaly"]
    for n in range(1, 10):
        engine.observe(event(clock(20000 + n * 600), "langgraph",
                             f"INFO langgraph run.completed tokens={10500 + n * 50} status=ok",
                             trace=f"c{n}"))
    # Against ITS OWN history a real jump still fires, and says whose it is.
    spike = engine.observe(event(clock(30000), "langgraph",
                                 "INFO langgraph run.completed tokens=40000 status=ok",
                                 trace="c99"))
    cost = [s for s in spike if s.detector == "CostAnomaly"]
    assert cost and "langgraph" in cost[0].metric and "\\" not in cost[0].metric


def test_a_step_counter_does_not_split_cost_history():
    engine = DetectionEngine(service="paideia")
    for n in range(10):
        engine.observe(event(clock(3600 + n * 60), "langgraph",
                             f"INFO langgraph llm.call step={n + 20} model=gpt-4o-mini tokens=5000",
                             trace=f"t{n}"))
    spike = engine.observe(event(clock(9000), "langgraph",
                                 "INFO langgraph llm.call step=77 model=gpt-4o-mini tokens=20000",
                                 trace="t99"))
    cost = [s for s in spike if s.detector == "CostAnomaly"]
    assert cost and "gpt-4o-mini" in cost[0].metric


def test_a_scheduled_job_is_not_a_silence():
    engine = DetectionEngine(service="paideia")
    signals = []
    # Sixty runs, every 20 minutes, each three lines a few seconds apart.
    for run in range(60):
        start = run * 1200
        for offset, step in ((0, "run.started"), (2, "llm.call"), (6, "run.completed")):
            signals += engine.observe(event(clock(start + offset), "summarize",
                                            f"INFO summarize {step}", trace=f"r{run}"))
    assert not [s for s in signals if s.detector == "SilenceDetector"]
    # Over three hours with no run at all is a silence (same day: a clock
    # that wraps past midnight is deliberately not judged).
    late = engine.observe(event(clock(60 * 1200 + 12000), "summarize",
                                "INFO summarize run.started", trace="r-late"))
    assert [s for s in late if s.detector == "SilenceDetector"]


# -- polling a connector ---------------------------------------------------------

def iso(minutes_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


def test_services_are_fed_in_time_order_and_polls_resume_after_a_gap():
    from atandra.l3_storage.store import ATANDRA_HOME
    from atandra.server import AtandraApp

    windows: list[int] = []
    rows: list[RawRecord] = []

    class Provider:
        def query_logs(self, query):
            windows.append(query.since_minutes)
            return [r for r in rows if not query.service or r.service == query.service]

    class Registry:
        def check(self, name):
            return {"ok": True}

        def build(self, name):
            return Provider()

        def services(self, name):
            return {"ok": True, "services": [{"name": "agent"}, {"name": "jobs"}]}

    # Pulled per service, "agent" (newest) comes back before "jobs" (older).
    rows[:] = [RawRecord("p", f"INFO agent run.completed n={n}", service="agent",
                         collected_at=iso(5 - n)) for n in range(3)]
    rows += [RawRecord("p", f"INFO jobs run.completed n={n}", service="jobs",
                       collected_at=iso(60 - n)) for n in range(3)]

    engine = AtandraApp()
    engine._stop.set()
    engine.registry = Registry()
    fed: list[str] = []
    try:
        engine.stream_provider("fixes-test", "")
        original = engine.pipeline.normalizer.feed
        engine.pipeline.normalizer.feed = lambda text, service, at: fed.append(at) or original(text, service, at)
        rows += [RawRecord("p", "INFO jobs run.completed n=late", service="jobs",
                           collected_at=iso(1))]
        engine.pull_provider()
        assert fed == sorted(fed)
        # Caught up: the next poll asks for the usual half hour...
        windows.clear()
        engine.pull_provider()
        assert windows and max(windows) == 30
        # ...but after a ninety-minute gap it reaches back to the last record.
        engine._provider_high_water = iso(95)
        windows.clear()
        engine.pull_provider()
        assert min(windows) >= 100
    finally:
        engine.stream_provider("")
        engine.close()
        shutil.rmtree(ATANDRA_HOME / "projects" / "fixes-test", ignore_errors=True)


def test_overlapping_jobs_on_a_schedule_are_not_a_silence():
    """Paideia's shape: two summary runs start in the same second every 20
    minutes, so most gaps between runs are ~0 and the MEDIAN said 2 s."""
    engine = DetectionEngine(service="paideia")
    signals = []
    for slot in range(60):
        start = slot * 1200
        for pair in range(2):
            for offset, step in ((0, "run.started"), (2, "llm.call"), (6, "run.completed")):
                signals += engine.observe(event(clock(start + offset + pair), "summarize",
                                                f"INFO summarize {step}", trace=f"r{slot}-{pair}"))
    assert not [s for s in signals if s.detector == "SilenceDetector"]
    late = engine.observe(event(clock(60 * 1200 + 12000), "summarize",
                                "INFO summarize run.started", trace="late"))
    assert [s for s in late if s.detector == "SilenceDetector"]


def test_a_low_volume_service_gets_an_early_stricter_latency_check():
    """A chatbot used a few times an hour: a 2-minute answer against a usual
    20 s went unreported for want of ten samples."""
    engine = DetectionEngine(service="paideia")
    for n, ms in enumerate((18500, 16200, 20100, 20056, 66700)):
        engine.observe(event(clock(3600 + n * 600), "langgraph",
                             f"INFO langgraph run.completed status=ok in {ms}ms", trace=f"c{n}"))
    slow = engine.observe(event(clock(9000), "langgraph",
                                "INFO langgraph run.completed status=ok in 119770ms", trace="slow"))
    shift = [s for s in slow if s.detector == "LatencyShift"]
    assert shift and shift[0].observed == 119770.0 and shift[0].baseline == 20056.0
    # 4x is not enough evidence on six samples.
    engine2 = DetectionEngine(service="paideia")
    for n in range(5):
        engine2.observe(event(clock(3600 + n * 600), "langgraph",
                              "INFO langgraph run.completed status=ok in 20000ms", trace=f"d{n}"))
    mild = engine2.observe(event(clock(9000), "langgraph",
                                 "INFO langgraph run.completed status=ok in 80000ms", trace="mild"))
    assert not [s for s in mild if s.detector == "LatencyShift"]


def test_steps_named_by_telemetry_map_to_their_code(tmp_path):
    from atandra.l4_understanding.codebase import analyze_repo
    (tmp_path / "graph.py").write_text(
        "def _generate_node_factory(writer):\n"
        "    async def write_reply(state):\n"
        "        return state\n"
        "    return write_reply\n"
        "\n"
        "def build(workflow, writer):\n"
        "    workflow.add_node('generate', _generate_node_factory(writer))\n"
        "\n"
        "async def process_event(req):\n"
        "    return req\n")
    found = analyze_repo(tmp_path).definitions()
    assert found["process_event"] == {"file": "graph.py", "line": 9, "function": "process_event"}
    assert found["generate"]["function"] == "_generate_node_factory"
    assert found["generate"]["line"] == 1


def test_opik_service_names_keep_the_function_spelling():
    from atandra.l1_ingestion.opik import slug
    assert slug("process_event") == "process_event"
    assert slug("LangGraph") == "langgraph" and slug("My Job!") == "my-job"


def test_a_named_step_maps_to_its_function_when_drafting_a_fix(tmp_path):
    """The step matcher existed but was never called: every incident from a
    connector ended in "no evidence line maps to source"."""
    from atandra.l4_understanding.codebase import analyze_repo
    from atandra.l8_action.remediate import RemediationAgent
    (tmp_path / "main.py").write_text("async def process_event(req):\n    return req\n")
    agent = RemediationAgent.__new__(RemediationAgent)
    agent.code = analyze_repo(tmp_path).to_dict()

    class NoMapper:
        def locate(self, evidence):
            return []

    agent.mapper = NoMapper()
    found = agent._locate(["INFO  process_event  run.completed trace_id=abc spans=1 in 18953ms"])
    assert found and found[0].file == "main.py" and found[0].line == 1


def test_watching_resumes_after_a_restart(tmp_path):
    from atandra.agent_actions import LocalOperations
    from atandra.server import AtandraApp

    started = []
    engine = AtandraApp()
    engine._stop.set()
    engine.providers = lambda: {"providers": [{"name": "paideia"}]}
    engine.stream_provider = lambda name, service="": started.append((name, service)) or {"ok": True}
    first = LocalOperations(engine, {}, {}, tmp_path / "state")
    first.provider_stream("paideia", "chatbot")
    first.close()
    again = LocalOperations(engine, {}, {}, tmp_path / "state")
    try:
        assert again.resume_watching()["ok"] is True
        assert started[-1] == ("paideia", "chatbot")
        again.detach()
        assert again.resume_watching()["ok"] is False   # stopping is remembered too
    finally:
        again.close()
        engine.close()


def test_a_slowdown_incident_asks_for_a_timed_reproducer():
    """A slowdown has no exception to reproduce, so the error-shaped rules
    produced reproducers that failed for the wrong reason."""
    from atandra.l8_action.remediate import _LATENCY_REPRODUCER, _latency_terms
    slow = {"signals": [{"detector": "LatencyShift", "metric": "process_event run completed ms",
                         "observed": 18953.0, "baseline": 57.5}]}
    terms = _latency_terms(slow)
    assert terms["budget_s"] == 3.0 and terms["delay_s"] > terms["budget_s"]
    text = _LATENCY_REPRODUCER.format(**terms)
    assert "19.0 s against a usual 0.06 s" in text and "elapsed < 3.0" in text
    # An error incident keeps the existing rules untouched.
    assert _latency_terms({"signals": [{"detector": "NoveltyDetector"}]}) is None


def test_missing_settings_are_read_from_how_code_reports_them():
    from atandra.l8_action.runner import missing_settings, placeholder_settings, PLACEHOLDER
    assert missing_settings("RuntimeError: AGENT_PLATFORM_SECRET is not set.") == ["AGENT_PLATFORM_SECRET"]
    assert missing_settings("FRAPPE_API_KEY / FRAPPE_API_SECRET are not set.") == ["FRAPPE_API_KEY", "FRAPPE_API_SECRET"]
    assert missing_settings("KeyError: 'OPENAI_API_KEY'") == ["OPENAI_API_KEY"]
    assert missing_settings("ValueError: everything is fine") == []


def test_only_demanded_settings_get_placeholders(tmp_path):
    """Filling every setting switched on tracing: the project sent spans from
    the sandbox with a placeholder key."""
    from atandra.l8_action.runner import placeholder_settings, PLACEHOLDER
    (tmp_path / ".env.example").write_text(
        "# comment\nSECRET=\nOPIK_API_KEY=\nDB_URL=http://localhost:8000 # local\n")
    assert placeholder_settings(tmp_path, "", {"SECRET"}) == {"SECRET": PLACEHOLDER}
    everything = placeholder_settings(tmp_path)
    assert everything["DB_URL"] == "http://localhost:8000" and everything["OPIK_API_KEY"] == PLACEHOLDER


def test_a_reproducer_that_does_not_compile_is_caught_before_running():
    from atandra.l8_action.remediate import _syntax_error
    assert "nonlocal" in _syntax_error("x = 0\ndef f():\n    nonlocal x\n")
    assert _syntax_error("print('ok')\n") == ""


def test_a_model_that_only_takes_its_default_temperature_still_answers(monkeypatch):
    """gpt-6-luna answers temperature=0.2 with a 400; every drafting call failed."""
    import io
    import urllib.error
    from atandra.l7_reasoning import router as router_module
    from atandra.l7_reasoning.governance import Budget
    monkeypatch.setenv("ATANDRA_MODEL_WRITE_PATCH", "openai:strict-model")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    sent = []

    def transport(url, headers, body, timeout):
        sent.append(dict(body))
        if "temperature" in body:
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(
                b'{"error":{"message":"Unsupported value: \'temperature\' does not support 0.2"}}'))
        return {"choices": [{"message": {"content": "OK"}}]}

    r = router_module.ModelRouter(budget=Budget(max_calls=3, min_interval_s=0))
    r._transport = transport
    assert r.chat("write_patch", [{"role": "user", "content": "hi"}], purpose="t") == "OK"
    assert "temperature" in sent[0] and "temperature" not in sent[1]
    assert r.chat("write_patch", [{"role": "user", "content": "hi"}], purpose="t") == "OK"
    assert "temperature" not in sent[2]          # remembered: no second 400
    router_module._DEFAULT_TEMPERATURE_ONLY.discard("strict-model")


def test_the_model_declining_is_reported_not_read_as_a_pass():
    from atandra.l8_action.remediate import _declined
    reason = _declined("# A valid reproducer cannot be written from the excerpts.\n# They omit the call.\n")
    assert "cannot be written" in reason
    assert _declined("import x\nassert x\n") == ""


def test_an_excerpt_reaches_to_the_end_of_the_function(tmp_path):
    from atandra.l8_action.mapper import Location
    from atandra.l8_action.remediate import RemediationAgent
    body = "\n".join(f"    step_{n} = {n}" for n in range(40))
    (tmp_path / "main.py").write_text(
        "async def process_event(req):\n    '''Doc.'''\n" + body +
        "\n    await client.post(classify_url)\n\ndef other():\n    pass\n")
    agent = RemediationAgent.__new__(RemediationAgent)
    agent.repo = tmp_path
    text = agent._excerpts([Location(file="main.py", line=1, source="", fragment="")])
    assert "client.post(classify_url)" in text and "def other" not in text


def test_an_excerpt_includes_the_function_the_handler_hands_work_to(tmp_path):
    from atandra.l4_understanding.codebase import analyze_repo
    from atandra.l8_action.mapper import Location
    from atandra.l8_action.remediate import RemediationAgent
    (tmp_path / "main.py").write_text(
        "import asyncio\n\n"
        "async def _run_process_event(req):\n"
        "    return await client.post(classify_url, json=req)\n\n"
        "async def process_event(req):\n"
        "    asyncio.create_task(_run_process_event(req))\n"
        "    return {'accepted': True}\n")
    agent = RemediationAgent.__new__(RemediationAgent)
    agent.repo = tmp_path
    agent.code = analyze_repo(tmp_path).to_dict()
    text = agent._excerpts([Location(file="main.py", line=6, source="", fragment="")])
    assert "called by process_event()" in text and "client.post(classify_url" in text


def test_code_a_model_wrote_runs_without_network(tmp_path, monkeypatch):
    """A reproducer reached a real local Redis through the project's graph client."""
    import socket
    import sys as _sys
    import threading
    from atandra.l8_action.runner import TestRunner, isolated
    command, how = isolated(["python3", "x.py"])
    if not how:
        pytest.skip("no network isolation available on this machine")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    def accept():
        try:
            server.accept()
        except OSError:
            pass

    threading.Thread(target=accept, daemon=True).start()
    probe = ("import socket\n"
             "try:\n"
             f"    socket.create_connection(('127.0.0.1', {port}), timeout=3)\n"
             "    print('REACHED')\n"
             "except OSError as e:\n"
             "    print('blocked', e)\n")
    result = TestRunner(tmp_path).run("probe.py", probe)
    server.close()
    assert result.exit_code == 0 and "blocked" in result.output and "REACHED" not in result.output
    monkeypatch.setenv("ATANDRA_SANDBOX_NETWORK", "allow")
    assert isolated(["python3"]) == (["python3"], "")


def test_a_repeated_line_is_found_by_the_hunk_header(tmp_path):
    """'except Exception:' occurs seven times in Paideia's main.py; the header
    said 589 for the one at 592, and the patch never applied."""
    from atandra.l8_action.runner import _tolerant_apply
    lines = []
    for block in range(5):
        lines += [f"def f{block}():", "    try:", "        work()", "    except Exception:", "        pass", ""]
    (tmp_path / "m.py").write_text("\n".join(lines) + "\n")
    patch = ("--- a/m.py\n+++ b/m.py\n@@ -16,2 +16,3 @@\n"
             "-    except Exception:\n+    except Exception as exc:\n+        note(exc)\n")
    applied, detail = _tolerant_apply(tmp_path, patch)
    assert applied, detail
    text = (tmp_path / "m.py").read_text().splitlines()
    assert text[15] == "    except Exception as exc:" and text.count("    except Exception:") == 4
    # No header near any of them: still refused, never guessed.
    (tmp_path / "m.py").write_text("\n".join(lines) + "\n")
    far = patch.replace("@@ -16,2 +16,3 @@", "@@ -200,2 +200,3 @@")
    assert _tolerant_apply(tmp_path, far)[0] is False


def test_a_hunk_with_no_line_numbers_is_given_its_real_header(tmp_path):
    """gpt-6-luna wrote '@@' with no numbers around a correct body; patch(1)
    refused the whole diff as malformed."""
    import subprocess
    from atandra.l8_action.runner import repair_hunks
    (tmp_path / "main.py").write_text(
        "async def run(req):\n"
        "\tawait fc.log(\n"
        "\t\tname=req,\n"
        "\t)\n"
        "\treturn 1\n")
    patch = ("--- a/main.py\n+++ b/main.py\n@@\n"
             "-\tawait fc.log(\n"
             "+\tawait asyncio.wait_for(fc.log(\n"
             " \t\tname=req,\n"
             "-\t)\n"
             "+\t), timeout=1.5)\n")
    fixed = repair_hunks(tmp_path, patch)
    assert "@@ -1,5 +1,5 @@" in fixed
    done = subprocess.run(["patch", "-p1", "--forward", "--silent"], input=fixed, text=True,
                          cwd=tmp_path, capture_output=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "wait_for(fc.log(" in (tmp_path / "main.py").read_text()
    # A block that occurs twice is never guessed.
    (tmp_path / "main.py").write_text("\tawait fc.log(\n\t\tname=req,\n\t)\n" * 2)
    assert repair_hunks(tmp_path, patch) == ""


def test_the_fix_timeout_sits_inside_the_time_budget():
    from atandra.l8_action.remediate import _latency_terms
    terms = _latency_terms({"signals": [{"detector": "LatencyShift", "observed": 18953.0, "baseline": 57.5}]})
    assert terms["patch_timeout_s"] < terms["budget_s"]
