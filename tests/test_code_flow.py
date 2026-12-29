"""Call paths read from a CodeGraph-shaped index. A tiny SQLite file stands in for a real index."""

import json
import sqlite3

from atandra.l4_understanding.codeflow import build_code_flow


def index(repo, nodes, edges):
    path = repo / ".codegraph"
    path.mkdir(parents=True)
    db = sqlite3.connect(path / "codegraph.db")
    db.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, kind TEXT, name TEXT, file_path TEXT, start_line INT, end_line INT)")
    db.execute("CREATE TABLE edges (id INTEGER PRIMARY KEY, source TEXT, target TEXT, kind TEXT, metadata TEXT)")
    db.executemany("INSERT INTO nodes VALUES (?,?,?,?,?,?)", nodes)
    db.executemany("INSERT INTO edges (source, target, kind, metadata) VALUES (?,?,?,?)",
                   [(s, t, k, json.dumps(m) if m else None) for s, t, k, m in edges])
    db.commit()
    db.close()


FLOW = {"nodes": [
    {"id": "entry:summarize", "band": "entry", "label": "POST /summarize", "source": "main.py:10", "kind": "http"},
    {"id": "entry:t", "band": "entry", "label": "main", "source": "tests/test_x.py:1", "kind": "main"},
    {"id": "op:summarize", "band": "work", "label": "summarize", "median_ms": 5500.0, "samples": 12,
     "observed": True, "incidents": ["INC-4"]},
    {"id": "dep:api.openai.com", "band": "depends", "label": "api.openai.com", "kind": "llm", "observed": True,
     "unguarded": 1, "call_sites": [{"source": "agents/llm.py:22", "guarded": False, "has_timeout": False}]},
    {"id": "dep:crm", "band": "depends", "label": "crm.local:8000", "kind": "local-service", "observed": False,
     "call_sites": [{"source": "config.py:3", "guarded": True, "has_timeout": True}]},
    {"id": "dep:never", "band": "depends", "label": "never.example", "call_sites": [{"source": "scripts/x.py:5"}]},
]}

NODES = [
    ("f:summarize", "function", "summarize", "main.py", 12, 20),       # its decorator sits on line 10
    ("f:run", "function", "_run", "main.py", 30, 40),
    ("f:ask", "function", "ask_llm", "agents/llm.py", 15, 30),
    ("f:crm", "function", "push_crm", "agents/crm.py", 1, 9),
    ("v:url", "variable", "CRM_URL", "config.py", 3, 3),
    ("f:get", "method", "get", "services/site_config.py", 50, 60),
    ("f:test", "function", "main", "tests/test_x.py", 1, 5),
]


def test_route_is_traced_to_the_dependencies_its_functions_call(tmp_path):
    index(tmp_path, NODES, [
        ("f:summarize", "f:run", "calls", {"confidence": 0.9, "resolvedBy": "exact-match", "refName": "_run"}),
        ("f:run", "f:ask", "calls", {"confidence": 0.9, "resolvedBy": "import", "refName": "llm.ask_llm"}),
        ("f:run", "f:crm", "calls", {"confidence": 0.6, "resolvedBy": "instance-method", "refName": "c.push_crm"}),
        ("f:crm", "v:url", "references", None),
        # A dict lookup resolved by name to an unrelated method in another file.
        ("f:run", "f:get", "calls", {"confidence": 0.9, "resolvedBy": "exact-match", "refName": "cache.get"}),
    ])
    flow = build_code_flow(tmp_path, FLOW)
    assert flow["ok"] and flow["state"] == "ready"
    [entry] = flow["entries"]  # the test-file entry is not part of the product's flow
    nodes = {n["id"]: n for n in entry["nodes"]}
    assert entry["handler"] == "summarize" and nodes["f:summarize"]["kind"] == "entry"
    assert nodes["f:summarize"]["median_ms"] == 5500.0 and nodes["f:summarize"]["incidents"] == ["INC-4"]
    assert "f:get" not in nodes
    edges = {(e["from"], e["to"]): e for e in entry["edges"]}
    assert edges[("f:ask", "dep:api.openai.com")]["guarded"] is False
    assert ("f:crm", "dep:crm") in edges          # reached through the module-level CRM_URL
    assert edges[("f:run", "f:crm")]["confidence"] == 0.6
    assert nodes["dep:crm"]["observed"] is False
    assert entry["summary"] == {"functions": 4, "dependencies": 2, "unguarded": 1, "incidents": ["INC-4"]}
    assert flow["unlinked_dependencies"] == ["never.example"]


def test_missing_or_foreign_index_is_a_state_not_a_guess(tmp_path):
    assert build_code_flow(tmp_path, FLOW)["state"] == "no_index"
    path = tmp_path / ".codegraph"
    path.mkdir()
    db = sqlite3.connect(path / "codegraph.db")
    db.execute("CREATE TABLE nodes (id TEXT)")
    db.execute("CREATE TABLE edges (id TEXT)")
    db.commit()
    db.close()
    result = build_code_flow(tmp_path, FLOW)
    assert result["ok"] is False and result["state"] == "unsupported"


def test_index_is_opened_read_only(tmp_path):
    index(tmp_path, NODES, [])
    db_path = tmp_path / ".codegraph" / "codegraph.db"
    before = db_path.read_bytes()
    build_code_flow(tmp_path, FLOW)
    assert db_path.read_bytes() == before
    assert sorted(p.name for p in db_path.parent.iterdir()) == ["codegraph.db"]
