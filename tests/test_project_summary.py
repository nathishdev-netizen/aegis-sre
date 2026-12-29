"""The whole-project summary written beside the brief. A scripted router stands in for the model; no network."""

from atandra.l4_understanding.comprehension import ProjectComprehension

FACTS = {"entrypoints": [{"path": "/process-event", "function": "process_event", "method": "POST"}],
         "external_calls": [{"function": "classify_message", "url": "https://api.openai.com/v1/chat/completions"}],
         "observed_operations": [{"operation": "process_event run completed"}], "dependencies": ["api.openai.com"]}
RUNTIME = {"incidents": {"total": 4, "by_status": {"open": 4}}, "runs": {"total": 83, "by_verdict": {"achieved": 70}}}


class Router:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, task, messages, purpose=""):
        self.calls.append((task, messages[0]["content"]))
        return self.replies.pop(0)


def test_summary_is_written_with_runtime_facts_and_grounded(tmp_path):
    router = Router("WHAT IT IS\nA service.",
                    "**Paideia** handles lead events through POST /process-event, which calls classify_message. "
                    "It also calls invented_helper_fn for storage. It has 4 open incidents.")
    doc = ProjectComprehension(tmp_path).generate(FACTS, router, runtime=RUNTIME)
    assert [task for task, _ in router.calls] == ["describe_project", "summarize_project"]
    assert '"total": 83' in router.calls[1][1]          # it saw how the project behaves
    summary = ProjectComprehension(tmp_path).summary()
    assert summary["text"].startswith("Paideia handles")  # markdown stripped
    assert "invented_helper_fn" not in summary["text"]    # ungrounded sentence dropped, and said so
    assert any("invented_helper_fn" in d for d in summary["dropped"])
    assert doc["summary"] == summary["text"]


def test_cached_brief_still_gets_a_summary_once(tmp_path):
    ProjectComprehension(tmp_path).generate(FACTS, Router("WHAT IT IS\nA service."))  # older brief, no summary
    router = Router("Paideia handles lead events.")
    ProjectComprehension(tmp_path).generate(FACTS, router, runtime=RUNTIME)
    assert [task for task, _ in router.calls] == ["summarize_project"]
    again = Router()
    ProjectComprehension(tmp_path).generate(FACTS, again, runtime=RUNTIME)
    assert again.calls == []                              # cached: no further spend


def test_no_model_means_no_summary_not_a_broken_one(tmp_path):
    ProjectComprehension(tmp_path).generate(FACTS, Router("WHAT IT IS\nA service.", None), runtime=RUNTIME)
    assert ProjectComprehension(tmp_path).summary() == {}
