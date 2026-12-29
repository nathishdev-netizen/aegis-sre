"""Call paths from a CodeGraph index, drawn as a flow per way in.

projectflow.py places every fact in three bands - ways in, the work, what it
leans on - but it cannot say which way in reaches which dependency: those
edges are marked weak ("declared in code"), so every operation looked linked
to every dependency. A CodeGraph index knows the real calls. This reads it
and answers, for each way in: which functions it runs, in order, and which of
the dependencies and measured operations those functions actually reach.

Read-only, and never a requirement:
  - the index is opened read-only (sqlite mode=ro); nothing is written to it
    or to the repository.
  - no index, or an index whose layout this does not recognise, is reported
    as a state for the UI ("no_index", "unsupported"), never guessed around.
  - no model is called. A node says only what the index and the logs show.

The index is CodeGraph's own SQLite file. Its `nodes` and `edges` tables are
read directly because walking hundreds of functions through the CLI, one
process per hop, took tens of seconds; the columns used are checked first.
"""

from __future__ import annotations

import json
import sqlite3
from collections import deque
from pathlib import Path
from typing import Any

_DB = Path(".codegraph") / "codegraph.db"
_NODE_COLUMNS = {"id", "kind", "name", "file_path", "start_line", "end_line"}
_EDGE_COLUMNS = {"source", "target", "kind"}
_CALLABLE = ("function", "method")

MAX_DEPTH = 5          # hops from the handler; deeper paths are rarely read
MAX_NODES = 36         # per way in: past this a flowchart stops being read
MAX_CHILDREN = 6       # per function, the ones that lead somewhere first
OPEN_DEPTH = 3         # every call is shown down to here, then only useful paths
# Code that is not the running service: its calls are not the product's flow.
_NOT_PRODUCTION = ("tests/", "test_", "_test.", "conftest", "/fixtures/")


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _split(source: str) -> tuple[str, int]:
    file, _, line = (source or "").rpartition(":")
    try:
        return file, int(line)
    except ValueError:
        return source or "", 0


# Method names every dict, list, str or file has. A bare `x.get(...)` resolved
# by name alone to some unrelated `def get` in another file is a false call:
# seen as `_summarize_lead -> site_config.get`, a dict lookup drawn as a hop
# into the crawler.
_BUILTIN_NAMES = {"get", "items", "keys", "values", "update", "pop", "append", "extend",
                  "insert", "remove", "clear", "copy", "setdefault", "format", "join",
                  "split", "strip", "replace", "lower", "upper", "startswith", "endswith",
                  "encode", "decode", "read", "write", "close", "open", "add", "discard",
                  "sort", "index", "count", "find", "run", "start", "stop", "send", "load", "dump"}


def _meta(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def _name_collision(how: dict[str, Any], source: dict[str, Any], target: dict[str, Any]) -> bool:
    ref = str(how.get("refName") or "")
    bare = ref.rpartition(".")[2]
    # Only an import ties a common name to another file's function; a match
    # by name, or by guessing the receiver's type, is not evidence of a call.
    return (bare in _BUILTIN_NAMES and source["file"] != target["file"]
            and how.get("resolvedBy") != "import")


def _production(path: str) -> bool:
    low = path.lower()
    return not any(part in low for part in _NOT_PRODUCTION)


class _Index:
    """The parts of a CodeGraph index a call path needs, held in memory."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.by_file: dict[str, list[dict[str, Any]]] = {}
        for nid, kind, name, path, start, end in db.execute(
                "SELECT id, kind, name, file_path, start_line, end_line FROM nodes "
                "WHERE kind IN ('function', 'method', 'variable', 'constant')"):
            node = {"id": nid, "kind": kind, "name": name, "file": path,
                    "start": int(start or 0), "end": int(end or start or 0)}
            self.nodes[nid] = node
            self.by_file.setdefault(path, []).append(node)
        self.calls: dict[str, list[str]] = {}
        self.confidence: dict[tuple[str, str], float] = {}
        self.users: dict[str, list[str]] = {}   # variable -> functions referencing it
        has_meta = "metadata" in _columns(db, "edges")
        for source, target, kind, meta in db.execute(
                "SELECT source, target, kind, " + ("metadata" if has_meta else "NULL") +
                " FROM edges WHERE kind IN ('calls', 'references')"):
            if source not in self.nodes or target not in self.nodes:
                continue
            if kind == "calls":
                how = _meta(meta)
                if _name_collision(how, self.nodes[source], self.nodes[target]):
                    continue
                targets = self.calls.setdefault(source, [])
                if target not in targets:
                    targets.append(target)
                score = how.get("confidence")
                if isinstance(score, (int, float)):
                    key = (source, target)
                    self.confidence[key] = max(self.confidence.get(key, 0.0), float(score))
            elif self.nodes[source]["kind"] in _CALLABLE:
                self.users.setdefault(target, []).append(source)

    def callable_at(self, file: str, line: int) -> dict[str, Any] | None:
        """The innermost function containing a line, or the one a decorator
        on that line belongs to (a route's line is often its decorator)."""
        nodes = [n for n in self.by_file.get(file, []) if n["kind"] in _CALLABLE]
        inside = [n for n in nodes if n["start"] <= line <= n["end"]]
        if inside:
            return max(inside, key=lambda n: n["start"])
        after = [n for n in nodes if 0 <= n["start"] - line <= 15]
        return min(after, key=lambda n: n["start"]) if after else None

    def users_of_line(self, file: str, line: int) -> list[str]:
        """Functions that use a module-level value declared on this line."""
        found = []
        for node in self.by_file.get(file, []):
            if node["kind"] not in _CALLABLE and node["start"] <= line <= node["end"]:
                found += self.users.get(node["id"], [])
        return found


def open_index(repo: str | Path) -> tuple[sqlite3.Connection | None, str]:
    path = Path(repo).expanduser() / _DB
    if not path.is_file():
        return None, "no_index"
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        if not (_NODE_COLUMNS <= _columns(db, "nodes") and _EDGE_COLUMNS <= _columns(db, "edges")):
            db.close()
            return None, "unsupported"
        return db, "ready"
    except sqlite3.Error:
        return None, "unsupported"


def build_code_flow(repo: str | Path, flow: dict[str, Any] | None) -> dict[str, Any]:
    """One call-path flowchart per way in, joined to the project flow's facts."""
    flow = flow or {}
    db, state = open_index(repo)
    if db is None:
        detail = {"no_index": "No code graph for this repository yet. Build it to see real call paths.",
                  "unsupported": "This CodeGraph index has a layout Atandra does not read yet."}[state]
        return {"ok": False, "state": state, "detail": detail}
    try:
        index = _Index(db)
    except sqlite3.Error as exc:
        return {"ok": False, "state": "unsupported", "detail": f"Could not read the code graph: {exc}"}
    finally:
        db.close()

    facts = flow.get("nodes") or []
    # Dependency -> the functions that call it (directly, or through a
    # module-level value such as a base URL that those functions use).
    reaches: dict[str, list[dict[str, Any]]] = {}
    for dep in (n for n in facts if n.get("band") == "depends"):
        for site in dep.get("call_sites") or []:
            file, line = _split(site.get("source", ""))
            owner = index.callable_at(file, line) if line else None
            if owner and owner["start"] <= line <= owner["end"]:
                callers = [owner["id"]]
            else:
                callers = index.users_of_line(file, line)
            for caller in callers:
                reaches.setdefault(caller, []).append({"dep": dep, "site": site})
    # Measured operations, by the function name the logs time them under.
    measured: dict[str, dict[str, Any]] = {}
    for op in (n for n in facts if n.get("band") == "work"):
        best = measured.get(op.get("label", ""))
        if best is None or (op.get("samples") or 0) > (best.get("samples") or 0):
            measured[op.get("label", "")] = op

    # Whether a function leads to a dependency or measured work: those paths
    # are what the chart exists to show, so they are kept before the rest.
    memo: dict[str, bool] = {}

    def leads(nid: str, depth: int, seen: frozenset) -> bool:
        if nid in memo:
            return memo[nid]
        node = index.nodes[nid]
        hit = nid in reaches or node["name"] in measured
        if not hit and depth < MAX_DEPTH:
            hit = any(leads(child, depth + 1, seen | {nid})
                      for child in index.calls.get(nid, []) if child not in seen)
        memo[nid] = hit
        return hit

    entries = []
    for entry in (n for n in facts if n.get("band") == "entry"):
        file, line = _split(entry.get("source", ""))
        if not _production(file):
            continue
        handler = index.callable_at(file, line) if line > 1 else None
        if handler is None and entry.get("kind") == "main":
            handler = next((n for n in index.by_file.get(file, [])
                            if n["kind"] in _CALLABLE and n["name"] == "main"), None)
        if handler is None:
            continue
        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        queue = deque([(handler["id"], 0)])
        nodes[handler["id"]] = _function(index.nodes[handler["id"]], 0, measured, entry)
        while queue and len(nodes) < MAX_NODES:
            nid, depth = queue.popleft()
            for hit in reaches.get(nid, []):
                dep = hit["dep"]
                did = dep["id"]
                if did not in nodes:
                    nodes[did] = _dependency(dep)
                edges.append({"from": nid, "to": did, "line": _split(hit["site"].get("source", ""))[1],
                              "guarded": bool(hit["site"].get("guarded")),
                              "has_timeout": bool(hit["site"].get("has_timeout"))})
            if depth >= MAX_DEPTH:
                continue
            children = [c for c in index.calls.get(nid, [])
                        if c != nid and _production(index.nodes[c]["file"])]
            children.sort(key=lambda c: not leads(c, depth + 1, frozenset({nid})))
            useful = [c for c in children if leads(c, depth + 1, frozenset({nid}))]
            # Near the top, plain calls show the shape of the handler; deeper
            # down only the paths that lead somewhere are worth a box.
            shown = (children if depth < OPEN_DEPTH else useful)[:MAX_CHILDREN]
            for child in shown:
                if len(nodes) >= MAX_NODES:
                    break
                score = index.confidence.get((nid, child))
                edges.append({"from": nid, "to": child, **({"confidence": round(score, 2)} if score is not None else {})})
                if child not in nodes:
                    nodes[child] = _function(index.nodes[child], depth + 1, measured)
                    queue.append((child, depth + 1))
        deps = [n for n in nodes.values() if n["kind"] == "dependency"]
        entries.append({
            "id": entry.get("id", "") + "@" + entry.get("source", ""),
            "label": entry.get("label", ""), "source": entry.get("source", ""),
            "route_kind": entry.get("kind", ""), "observed": bool(entry.get("observed")),
            "handler": handler["name"],
            "summary": {"functions": sum(1 for n in nodes.values() if n["kind"] != "dependency"),
                        "dependencies": len(deps),
                        "unguarded": sum(1 for e in edges if "guarded" in e and not e["guarded"]),
                        "incidents": sorted({i for n in nodes.values() for i in n.get("incidents", [])})},
            "truncated": len(nodes) >= MAX_NODES,
            "nodes": list(nodes.values()), "edges": _unique(edges),
        })
    # Routes people call first, then those that reach the most.
    entries.sort(key=lambda e: (e["route_kind"] != "http", -len(e["summary"]["incidents"]),
                                -e["summary"]["dependencies"], e["label"]))
    linked = {d for e in entries for d in (n["id"] for n in e["nodes"] if n["kind"] == "dependency")}
    unlinked = [n.get("label", "") for n in facts if n.get("band") == "depends" and n.get("id") not in linked]
    return {"ok": True, "state": "ready", "entries": entries, "unlinked_dependencies": unlinked,
            "limits": {"depth": MAX_DEPTH, "nodes": MAX_NODES, "children": MAX_CHILDREN}}


def _function(node: dict[str, Any], depth: int, measured: dict, entry: dict | None = None) -> dict[str, Any]:
    op = measured.get(node["name"])
    out = {"id": node["id"], "kind": "entry" if entry else "function", "label": node["name"],
           "file": node["file"], "line": node["start"], "depth": depth}
    if entry:
        out["route"] = entry.get("label", "")
    if op:
        out.update(measured=True, observed=bool(op.get("observed")), median_ms=op.get("median_ms"),
                   p95_ms=op.get("p95_ms"), samples=op.get("samples"), incidents=list(op.get("incidents") or []))
    return out


def _dependency(dep: dict[str, Any]) -> dict[str, Any]:
    return {"id": dep["id"], "kind": "dependency", "label": dep.get("label", ""),
            "dep_kind": dep.get("kind", ""), "observed": bool(dep.get("observed")),
            "unguarded": int(dep.get("unguarded") or 0), "incidents": list(dep.get("incidents") or []),
            "running_here": bool(dep.get("running_here"))}


def _unique(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, out = set(), []
    for edge in edges:
        key = (edge["from"], edge["to"])
        if key not in seen:
            seen.add(key)
            out.append(edge)
    return out
