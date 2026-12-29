"""Regression tests - the CodeGraph bridge.

The failure modes of an optional external dependency: becoming mandatory,
lying when absent, spending a scarce investigation step to say "unavailable",
and - the one that would breach our own isolation rule - writing inside the
user's repository without being asked.
"""

from __future__ import annotations

import json as _json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from atandra.l4_understanding.codegraph import (  # noqa: E402
    CodeGraph, index_present, status)


def _repo_with_index(has_index: bool) -> str:
    root = Path(tempfile.mkdtemp())
    if has_index:
        (root / ".codegraph").mkdir()
    return str(root)


def test_a_repo_without_an_index_is_reported_not_guessed():
    repo = _repo_with_index(False)
    assert index_present(repo) is False
    answer = CodeGraph(repo).explore("what calls process_event?")
    assert "no code graph" in answer
    assert "process_event" not in answer, "it answered a question it cannot answer"


def test_a_missing_cli_degrades_to_todays_behaviour():
    """An enhancement may never become a dependency. With no CLI the status
    says so plainly and nothing raises."""
    state = status(_repo_with_index(False))
    assert state["state"] in ("no_cli", "no_index")
    assert state["detail"]


def test_atandra_never_builds_the_index_itself():
    """`codegraph init` writes .codegraph/ INTO the project directory. Our
    isolation rule says Atandra writes only under ~/.atandra, so building the
    graph must be an explicit user action through one named method - never a
    side effect of attaching, analyzing, or exploring."""
    import inspect
    from atandra.l4_understanding import codegraph

    # Behaviour, not prose: the word "init" appears in this module's own
    # docstring explaining the rule, and in `def __init__`. Grepping for it
    # failed on the documentation of the very promise it checks. What must
    # hold is that nothing here SHELLS OUT to build an index.
    source = inspect.getsource(codegraph)
    for runner in ("subprocess.run", "subprocess.Popen", "os.system",
                   "check_output", "check_call"):
        assert runner not in source, (
            f"the bridge module can run {runner} - an index build is a side "
            "effect away")

    from atandra.server import AtandraApp
    build = inspect.getsource(AtandraApp.build_code_graph)
    assert '"init"' in build, "the one build path does not call the CLI"
    for method in (AtandraApp.analyze_project, AtandraApp.attach):
        assert "build_code_graph" not in inspect.getsource(method), \
            "building the graph happens as a side effect"


def test_the_tool_is_offered_only_when_a_graph_exists():
    """A tool that always answers "not available" burns one of six
    investigation steps to say nothing."""
    import inspect
    from atandra.server import AtandraApp
    source = inspect.getsource(AtandraApp._investigation_tools)
    # A code-reading tool is only worth a step when there is code to read.
    assert 'if self._load_code():' in source, (
        "the code tool is registered unconditionally - it will spend a step "
        "to answer 'not available'")
    assert 'tools["get_code_for"] = get_code_for' in source


def test_a_graph_reply_is_returned_and_capped():
    """The graph answers with source and call paths; a huge reply must not
    flood a prompt."""
    repo = _repo_with_index(True)
    graph = CodeGraph(repo)

    class FakeClient:
        def __init__(self, *a, **k): pass
        def list_tools(self): return [{"name": "codegraph_explore"}]
        def call_tool(self, name, args): return "x" * 9000
        def close(self): pass

    import atandra.l1_ingestion.providers as providers
    real = providers.McpClient
    providers.McpClient = FakeClient
    try:
        answer = graph.explore("anything")
    finally:
        providers.McpClient = real
    assert len(answer) <= 4000, f"reply not capped: {len(answer)}"


def test_a_build_without_the_cli_refuses_rather_than_half_running():
    from atandra.server import AtandraApp
    app = AtandraApp.__new__(AtandraApp)
    app.code_analysis = {}
    app._load_code = lambda: {}
    assert app.build_code_graph()["ok"] is False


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
    print(f"\n{'FAILED' if failures else 'All codegraph tests passed'}")
    sys.exit(1 if failures else 0)
