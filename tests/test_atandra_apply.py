"""T2: applying a patch to the working tree, and taking it back.

Every test here is about the rollback, not the write. Applying is easy;
what makes it safe to offer is that a change the project's own tests
disagree with leaves no trace.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from atandra.l8_action.apply import (  # noqa: E402
    PatchApplier, dirty_files, find_suite)
from atandra.l8_action.gate import AutonomyGate  # noqa: E402


def _repo(with_suite: bool = True, passing: bool = True) -> Path:
    """A tiny git repo with one source file and its own test suite."""
    root = Path(tempfile.mkdtemp(prefix="atandra-apply-test-"))
    (root / "svc.py").write_text("def greet():\n    return 'hi'\n")
    if with_suite:
        (root / "tests").mkdir()
        # unittest.TestCase, not a bare def: `def test_x(): self.assertEqual(...)`
        # has no self, is collected by nothing, and the suite passes vacuously -
        # which silently stopped this file from testing the revert at all.
        (root / "tests" / "test_svc.py").write_text(
            "import sys, unittest; sys.path.insert(0, '.')\n"
            "from svc import greet\n"
            "class TestSvc(unittest.TestCase):\n"
            "    def test_greet(self):\n"
            "        self.assertEqual(greet(), %r)\n" % ("hi" if passing else "UNCHANGED"))
    subprocess.run(["git", "init", "-q"], cwd=root, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "base"], cwd=root, capture_output=True)
    return root


_GOOD_PATCH = """--- a/svc.py
+++ b/svc.py
@@
-    return 'hi'
+    return 'hi'  # documented
"""

_BREAKING_PATCH = """--- a/svc.py
+++ b/svc.py
@@
-    return 'hi'
+    return 'BROKEN'
"""


def test_a_patch_that_breaks_your_tests_is_reverted_not_left_behind():
    """The whole point of T2. A patch proved it fixes what it claimed - in a
    sandbox, against its own reproducer. It proved nothing about everything
    else, and that is exactly what a user cannot eyeball."""
    repo = _repo()
    before = (repo / "svc.py").read_text()
    result = PatchApplier(repo).apply(_BREAKING_PATCH)
    assert result.applied is False, result.detail
    assert result.reverted is True, result.detail
    assert (repo / "svc.py").read_text() == before, "file was left modified"
    assert "REVERTED" in result.detail


def test_a_patch_your_tests_accept_stays_applied():
    repo = _repo()
    result = PatchApplier(repo).apply(_GOOD_PATCH)
    assert result.applied is True, result.detail
    assert result.reverted is False
    assert "documented" in (repo / "svc.py").read_text()
    assert result.suite, "no suite was run"


def test_revert_puts_the_file_back_after_a_successful_apply():
    """Applied and passing is still not permanent: the button that makes
    applying safe is the one that undoes it."""
    repo = _repo()
    original = (repo / "svc.py").read_text()
    applier = PatchApplier(repo)
    applied = applier.apply(_GOOD_PATCH)
    assert applied.applied is True
    back = applier.revert(applied.backup_path, applied.files)
    assert back.reverted is True, back.detail
    assert (repo / "svc.py").read_text() == original


def test_uncommitted_work_blocks_the_apply():
    """A user who cannot tell their own edits from ours can review neither,
    and `git checkout` would take both."""
    repo = _repo()
    (repo / "svc.py").write_text("def greet():\n    return 'my own edit'\n")
    result = PatchApplier(repo).apply(_GOOD_PATCH)
    assert result.applied is False
    assert "uncommitted" in result.detail
    assert "my own edit" in (repo / "svc.py").read_text()


def test_a_repo_with_no_suite_is_applied_but_says_nothing_checked_it():
    """Silence must not read as approval: no suite is not the same as a
    suite that passed."""
    repo = _repo(with_suite=False)
    result = PatchApplier(repo).apply(_GOOD_PATCH)
    assert result.applied is True, result.detail
    assert "no test suite" in result.detail
    assert result.suite == ""


def test_a_patch_naming_no_real_file_changes_nothing():
    repo = _repo()
    result = PatchApplier(repo).apply(
        "--- a/nope.py\n+++ b/nope.py\n@@\n-x\n+y\n")
    assert result.applied is False
    assert "names no file" in result.detail


def test_t0_and_t1_can_never_write_to_the_repo():
    """Autonomy is a tier, checked mechanically - not a model's confidence."""
    for tier in ("T0", "T1"):
        verdict = AutonomyGate(tier=tier).permits_apply()
        assert verdict.allowed is False, tier
        assert "never writes" in verdict.reason
    assert AutonomyGate(tier="T2").permits_apply().allowed is True


def test_merging_does_not_exist_at_any_tier():
    """T3 is absent by construction, not by configuration."""
    for tier in ("T0", "T1", "T2"):
        assert AutonomyGate(tier=tier).can_merge() is False, tier


def test_the_projects_own_suite_is_discovered_not_guessed():
    repo = _repo()
    found = find_suite(repo)
    assert found is not None
    assert found[0] in ("pytest", "unittest")
    assert dirty_files(repo) == []


def _monorepo() -> Path:
    """A monorepo shaped like paideia: a stub suite at the root, the REAL
    service suite one level down with its own venv and its own interpreter."""
    root = Path(tempfile.mkdtemp(prefix="atandra-mono-test-"))
    (root / "tests").mkdir()
    (root / "tests" / "test_stub.py").write_text(
        "import unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_broken(self):\n"
        "        raise ImportError('this stub has nothing to do with the service')\n")
    svc = root / "services" / "chatbot"
    (svc / "agents").mkdir(parents=True)
    (svc / "agents" / "orchestrator.py").write_text("def route():\n    return 'hi'\n")
    (svc / "tests").mkdir()
    (svc / "tests" / "test_route.py").write_text(
        "import sys, unittest; sys.path.insert(0, '.')\n"
        "from agents.orchestrator import route\n"
        "class T(unittest.TestCase):\n"
        "    def test_route(self):\n"
        "        self.assertEqual(route(), 'hi')\n")
    # The service's own venv, as a real monorepo has. Symlinked to whatever
    # interpreter is running the test so it is genuinely executable.
    venv_bin = svc / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python3").symlink_to(sys.executable)
    (svc / "venv" / "pyvenv.cfg").write_text("home = /usr\n")
    subprocess.run(["git", "init", "-q"], cwd=root, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "base"], cwd=root, capture_output=True)
    return root


def test_the_suite_beside_the_patched_file_wins_over_a_root_stub():
    """The real failure this prevents: a patch to services/chatbot ran the
    monorepo ROOT's unrelated tests/ under Atandra's OWN 3.9 interpreter. Both
    root tests failed to import, and the user was told their suite "was
    ALREADY failing" - about a suite their project never runs."""
    repo = _monorepo()
    found = find_suite(repo, ["services/chatbot/agents/orchestrator.py"])
    assert found is not None
    _name, command, directory, python = found
    assert directory == repo / "services" / "chatbot", directory
    assert "services/chatbot/venv" in python, python
    assert command[0] == python, command


def test_the_suite_runs_under_the_projects_interpreter_not_atandras():
    """Atandra runs in its own venv. A hardcoded "python3" is Atandra's python,
    which has none of the project's dependencies - and the import errors that
    follow are indistinguishable from a genuinely failing suite."""
    repo = _monorepo()
    found = find_suite(repo, ["services/chatbot/agents/orchestrator.py"])
    assert found is not None
    assert found[3] != "python3", "fell back to whatever python is on PATH"
    assert Path(found[3]).is_file()


def test_a_monorepo_patch_is_verified_by_the_right_suite_end_to_end():
    """The whole chain, not just discovery: a good patch to a service stays
    applied and reports the SERVICE's suite, never the root stub's."""
    repo = _monorepo()
    result = PatchApplier(repo).apply(
        "--- a/services/chatbot/agents/orchestrator.py\n"
        "+++ b/services/chatbot/agents/orchestrator.py\n"
        "@@\n"
        "-    return 'hi'\n"
        "+    return 'hi'  # documented\n")
    assert result.applied is True, result.detail
    assert result.reverted is False, result.detail
    assert "ALREADY failing" not in result.detail, result.detail
    assert "services/chatbot" in result.suite, result.suite


def _repo_with_costly_suite() -> Path:
    """A repo whose suite, if run, writes SPENT - standing in for the live LLM
    and database calls a real project's tests make."""
    root = Path(tempfile.mkdtemp(prefix="atandra-cost-test-"))
    (root / "svc.py").write_text("def greet():\n    raise ValueError('boom')\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_costly.py").write_text(
        "import unittest, pathlib\n"
        "class T(unittest.TestCase):\n"
        "    def test_costly(self):\n"
        "        pathlib.Path('SPENT').write_text('money')\n")
    subprocess.run(["git", "init", "-q"], cwd=root, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "base"], cwd=root, capture_output=True)
    return root


_FIXING_PATCH = ("--- a/svc.py\n+++ b/svc.py\n@@\n"
                 "-    raise ValueError('boom')\n+    return 'hi'\n")
_REPRODUCER = ("import sys; sys.path.insert(0,'.')\n"
               "from svc import greet\n"
               "assert greet() == 'hi', 'still broken'\n")


def test_the_reproducer_verifies_the_fix_without_spending_on_your_suite():
    """Verifying cost real money. paideia's 136 tests are five files of live
    LLM and SurrealDB calls, and apply() runs the suite TWICE (baseline, then
    patched) - so one click was ~18 minutes and ~124 LLM-backed tests, spent
    without the user being told. Atandra's own reproducer proves the same patch
    landed, for free."""
    repo = _repo_with_costly_suite()
    result = PatchApplier(repo).apply(_FIXING_PATCH, run_tests=False,
                                      reproducer=_REPRODUCER)
    assert result.applied is True, result.detail
    assert result.reverted is False
    assert not (repo / "SPENT").exists(), "the costly suite was run anyway"
    assert result.suite == "reproducer"
    assert "return 'hi'" in (repo / "svc.py").read_text()


def test_a_patch_its_own_reproducer_rejects_is_reverted():
    """Skipping the suite must not mean skipping verification. A patch that
    applies cleanly but does not actually fix the bug has to come back out -
    otherwise "free" would just mean "unchecked"."""
    repo = _repo_with_costly_suite()
    before = (repo / "svc.py").read_text()
    result = PatchApplier(repo).apply(
        "--- a/svc.py\n+++ b/svc.py\n@@\n"
        "-    raise ValueError('boom')\n+    raise ValueError('still boom')\n",
        run_tests=False, reproducer=_REPRODUCER)
    assert result.applied is False, result.detail
    assert result.reverted is True
    assert (repo / "svc.py").read_text() == before, "file left modified"
    assert "REVERTED" in result.detail


def test_atandra_never_leaves_its_test_file_in_your_repo():
    """The reproducer is Atandra's, not the project's. Leaving atandra_reproducer.py
    behind would show up in the user's next `git status` as a file they did not
    write."""
    repo = _repo_with_costly_suite()
    PatchApplier(repo).apply(_FIXING_PATCH, run_tests=False,
                             reproducer=_REPRODUCER)
    assert not (repo / "atandra_reproducer.py").exists()


def test_skipping_the_suite_says_so_rather_than_implying_all_is_well():
    """Silence must not read as approval: a free check on the patch is not a
    check on everything else, and the user has to be told which they got."""
    repo = _repo_with_costly_suite()
    result = PatchApplier(repo).apply(_FIXING_PATCH, run_tests=False,
                                      reproducer=_REPRODUCER)
    assert "NOT run" in result.detail, result.detail


def test_the_reproducer_runs_from_the_services_import_root():
    """The real failure: the free check wrote atandra_reproducer.py to the REPO
    ROOT and ran it there, so a monorepo service's reproducer died on
    "ModuleNotFoundError: No module named 'agents.orchestrator'" and a perfectly
    good patch was reverted for it.

    A service is its own import root. T2's sandbox already knew this - the fix
    was to reuse _import_root and _interpreter_for rather than re-derive the
    paths, which is how the bug got in."""
    from atandra.l8_action.apply import verify_with_reproducer
    from atandra.l8_action.runner import _import_root

    repo = _monorepo()
    hint = "services/chatbot/agents/orchestrator.py"
    root = _import_root(repo, hint)
    assert root == repo / "services" / "chatbot", root

    # Imports by the package name that only resolves FROM the service dir.
    passed, output = verify_with_reproducer(
        repo,
        "from agents.orchestrator import route\n"
        "assert route() == 'hi', 'wrong answer'\n",
        hint)
    assert passed, output
    assert "ModuleNotFoundError" not in output, output
    # Cleaned up from the import root, not just the repo root.
    assert not (root / "atandra_reproducer.py").exists()
    assert not (repo / "atandra_reproducer.py").exists()


def test_durations_are_parsed_from_pytests_own_output():
    """Which tests are cheap is a MEASUREMENT, not a guess. Reading imports was
    tried first and failed: scanning for ChatOpenAI/Surreal/CrossEncoder marked
    34 of 35 classes in paideia costly, including one that runs 12 tests in
    1.77s, because an import says nothing about whether the thing is mocked."""
    from atandra.l8_action import fasttests

    output = (
        "============================= slowest durations ==========\n"
        "10.51s call     tests/test_api.py::TestChat::test_live\n"
        "0.02s call     tests/test_unit.py::TestX::test_fast\n"
        "0.30s setup    tests/test_unit.py::TestX::test_fast\n"
        "0.00s teardown tests/test_unit.py::TestX::test_fast\n")
    durations = fasttests.parse_durations(output)
    # setup+call+teardown, summed: a fixture that opens a database is expensive
    # even when the call itself is instant.
    assert abs(durations["tests/test_unit.py::TestX::test_fast"] - 0.32) < 0.001
    assert abs(durations["tests/test_api.py::TestChat::test_live"] - 10.51) < 0.001

    fast = fasttests.fast_nodes(durations)
    assert fast == ["tests/test_unit.py::TestX::test_fast"], fast


def test_a_test_whose_fixture_is_slow_is_not_called_fast():
    """The one that would matter most if it were wrong: a test whose CALL is
    instant but whose setup opens a database costs exactly as much as a slow
    test. Charging it only for the call would let the costly ones through -
    which is the whole thing this is meant to prevent."""
    from atandra.l8_action import fasttests

    durations = fasttests.parse_durations(
        "0.01s call     tests/t.py::test_db\n"
        "9.90s setup    tests/t.py::test_db\n")
    assert fasttests.fast_nodes(durations) == []


def test_edited_tests_invalidate_the_timings():
    """Timings describe the tests that were measured. Edit one, or add a new
    one, and its cost is unknown again - and unknown must not mean "assumed
    free", or a new expensive test would be silently skipped forever."""
    import time as _time
    from atandra.l8_action import fasttests

    repo = Path(tempfile.mkdtemp(prefix="atandra-timing-test-"))
    suite = repo / "tests"
    suite.mkdir()
    (suite / "test_a.py").write_text("def test_a():\n    assert True\n")
    first = fasttests.fingerprint(suite)

    fasttests.save(repo, suite, {"tests/test_a.py::test_a": 0.01})
    assert fasttests.load(repo, suite), "timings did not survive a clean read"

    _time.sleep(1.1)  # mtime has 1s resolution
    (suite / "test_b.py").write_text("def test_b():\n    assert True\n")
    assert fasttests.fingerprint(suite) != first, "a new test did not change it"
    assert fasttests.load(repo, suite) is None, (
        "stale timings were reused after the tests changed")


def test_focused_mode_with_no_related_test_relies_on_the_reproducer():
    """Focused means the project's tests that touch the change. When none do,
    the reproducer is the only check there is: keep the patch, say exactly
    that, and never fall through to the full (costly) suite."""
    repo = _repo_with_costly_suite()
    result = PatchApplier(repo).apply(_FIXING_PATCH, fast_only=True,
                                      reproducer=_REPRODUCER)
    assert result.applied is True, result.detail
    assert "reproducer only" in result.detail, result.detail
    assert result.suite == "reproducer"
    assert not (repo / "SPENT").exists(), "it ran the costly suite anyway"


def test_focused_mode_runs_untimed_related_tests_and_times_them():
    """No timings yet is not a reason to refuse: run ONLY the related test
    files, and record their timings so the next apply can pick quick ones.
    The unrelated, costly file must not run."""
    from atandra.l8_action import fasttests

    repo = _repo_with_costly_suite()
    (repo / "tests" / "test_svc.py").write_text(
        "import sys; sys.path.insert(0, '.')\n"
        "from svc import greet\n"
        "def test_greet():\n    assert greet() == 'hi'\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "svc test"], cwd=repo, capture_output=True)
    result = PatchApplier(repo).apply(_FIXING_PATCH, fast_only=True,
                                      reproducer=_REPRODUCER)
    if "can only measure" in result.detail:
        return  # no pytest in this environment - nothing to measure with
    assert result.applied is True, result.detail
    assert "related test file" in result.suite, result.suite
    assert not (repo / "SPENT").exists(), "an unrelated costly test ran"
    timings = fasttests.load(repo, repo) or fasttests.load(repo, repo / "tests")
    assert timings and any("test_svc.py" in n for n in timings), timings


def test_related_tests_stay_inside_the_suites_own_testpaths():
    """A monorepo service with its own pytest config is a separate project, and
    installed packages ship test files too. Mixing either into the root run
    broke collection (two `tests` packages), and the bare parent package name
    ("agents") matched every test in the project. Only the suite's own
    testpaths, matched on the changed module itself."""
    from atandra.l8_action import fasttests

    repo = Path(tempfile.mkdtemp(prefix="atandra-rel-paths-"))
    (repo / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n")
    (repo / "agents").mkdir()
    (repo / "agents" / "classify.py").write_text("X = 1\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_classify.py").write_text("from agents import classify\n")
    (repo / "tests" / "test_other.py").write_text("from agents import summarize\n")
    svc = repo / "services" / "ingest"
    (svc / "tests").mkdir(parents=True)
    (svc / "pytest.ini").write_text("[pytest]\n")
    (svc / "tests" / "test_x.py").write_text("import classify\n")
    venv = repo / "venv" / "lib" / "site-packages" / "pkg"
    venv.mkdir(parents=True)
    (venv / "test_bad.py").write_bytes(b"classify \xa4\xff")

    files = fasttests.relevant_files(repo, repo, ["agents/classify.py"])
    assert files == ["tests/test_classify.py"], files


def test_only_tests_that_touch_the_changed_code_are_selected():
    """Cheapness is not the point; relevance is. Selecting purely on duration
    ran test_graph_tools, test_observability and test_vector_tools against a
    patch to the ORCHESTRATOR - 45 tests that pass whatever that patch did,
    which reads as verification and is not. Relevance first, cost second."""
    from atandra.l8_action import fasttests

    repo = Path(tempfile.mkdtemp(prefix="atandra-rel-test-"))
    suite = repo / "tests"
    suite.mkdir(parents=True)
    (repo / "orchestrator.py").write_text("def route():\n    return 'x'\n")
    (suite / "test_orchestrator.py").write_text(
        "from orchestrator import route\ndef test_r():\n    assert route()\n")
    (suite / "test_unrelated.py").write_text(
        "def test_u():\n    assert True\n")

    durations = {
        "tests/test_orchestrator.py::test_r": 0.01,
        "tests/test_unrelated.py::test_u": 0.01,   # just as cheap
    }
    nodes, why = fasttests.select(durations, repo, repo, ["orchestrator.py"])
    assert nodes == ["tests/test_orchestrator.py::test_r"], nodes
    assert "exercise the changed code" in why, why


def test_no_relevant_test_says_so_instead_of_passing_on_zero():
    """A patch no test mentions cannot be verified by the project's tests.
    Reporting success on an empty selection would be the worst outcome here -
    green because nothing ran."""
    from atandra.l8_action import fasttests

    repo = Path(tempfile.mkdtemp(prefix="atandra-rel-none-"))
    suite = repo / "tests"
    suite.mkdir(parents=True)
    (suite / "test_unrelated.py").write_text("def test_u():\n    assert True\n")

    nodes, why = fasttests.select(
        {"tests/test_unrelated.py::test_u": 0.01}, repo, repo,
        ["some/other/module.py"])
    assert nodes == []
    assert "no test file mentions" in why, why


def test_a_relevant_but_expensive_test_is_not_silently_dropped():
    """Relevant AND affordable is the goal. When the relevant tests all cost
    money, that is worth saying - not quietly returning a smaller green run."""
    from atandra.l8_action import fasttests

    repo = Path(tempfile.mkdtemp(prefix="atandra-rel-slow-"))
    suite = repo / "tests"
    suite.mkdir(parents=True)
    (repo / "orchestrator.py").write_text("def route():\n    return 'x'\n")
    (suite / "test_orchestrator.py").write_text(
        "from orchestrator import route\ndef test_r():\n    assert route()\n")

    nodes, why = fasttests.select(
        {"tests/test_orchestrator.py::test_r": 30.0}, repo, repo,
        ["orchestrator.py"])
    assert nodes == []
    assert "quick enough" in why, why


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  PASS  {name}")
            except AssertionError as exc:
                failures += 1
                print(f"  FAIL  {name}: {exc}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"  ERROR {name}: {exc.__class__.__name__}: {exc}")
    print(f"\n{'FAILED' if failures else 'All apply tests passed'}"
          f"{f' ({failures} failing)' if failures else ''}")
    sys.exit(1 if failures else 0)
