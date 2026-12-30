"""Projects own their sources and repositories; every change goes through review."""

import time

import pytest

from atandra.projects import ProjectError, ProjectRegistry


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(tmp_path / "operations.db")


def test_a_new_project_gets_a_stable_id_from_its_name(registry):
    first = registry.create("Checkout API")
    second = registry.create("checkout   api")
    assert (first["id"], first["name"]) == ("checkout-api", "Checkout API")
    assert second["id"] == "checkout-api-2"
    renamed = registry.rename("checkout-api", "Payments")
    assert (renamed["id"], renamed["name"]) == ("checkout-api", "Payments")


def test_a_project_reads_files_together_or_one_connector_alone(registry):
    registry.create("Checkout")
    registry.add_source("checkout", "file", "api")
    registry.add_source("checkout", "file", "worker")
    with pytest.raises(ProjectError, match="one connector on its own"):
        registry.add_source("checkout", "connector", "signoz")
    with pytest.raises(ProjectError, match="already part"):
        registry.add_source("checkout", "file", "api")
    registry.create("Traces")
    registry.add_source("traces", "connector", "signoz", "api")
    with pytest.raises(ProjectError, match="cannot be combined"):
        registry.add_source("traces", "file", "api")
    assert [row["ref"] for row in registry.get("checkout")["sources"]] == ["api", "worker"]


def test_the_first_linked_repository_is_used_until_another_is_chosen(registry):
    registry.create("Checkout")
    registry.link_repo("checkout", "api", default=False)
    registry.link_repo("checkout", "lib", default=False)
    assert registry.default_repo("checkout") == "api"
    registry.link_repo("checkout", "lib", default=True)
    assert registry.default_repo("checkout") == "lib"
    registry.unlink_repo("checkout", "lib")
    assert registry.default_repo("checkout") == "api"


def test_existing_projects_are_adopted_once_under_the_names_they_were_recorded_with(registry, tmp_path):
    root = tmp_path / "projects"
    for folder in ("shipyard", "signoz-api-worker", "old-run", "_scratch"):
        (root / folder).mkdir(parents=True)
    adopted = registry.adopt(root, {"shipyard"}, {"signoz"}, {"signoz:api+worker", ""})
    # The slugged folder is the recorded connector project, not a second project.
    assert adopted == ["old-run", "shipyard", "signoz:api+worker"]
    assert registry.get("shipyard")["sources"] == [{"kind": "file", "ref": "shipyard", "service": ""}]
    assert registry.get("signoz:api+worker")["sources"] == [
        {"kind": "connector", "ref": "signoz", "service": "api,worker"}]
    assert registry.get("old-run")["sources"] == []
    registry.remove("old-run")
    assert registry.adopt(root, {"shipyard"}, {"signoz"}, set()) == []
    assert registry.get("old-run") is None


@pytest.fixture
def operations(tmp_path, monkeypatch):
    from atandra import agent_actions, server
    from atandra.l1_ingestion.providers import ProviderRegistry
    from atandra.l3_storage import store
    from atandra.agent_actions import LocalOperations
    from atandra.server import AtandraApp
    from app.core import llm
    for module in (agent_actions, server, store):
        monkeypatch.setattr(module, "ATANDRA_HOME", tmp_path / "home")
    monkeypatch.setattr(server, "RECENT_PATH", tmp_path / "home" / "recent.json")
    monkeypatch.setattr(llm, "is_available", lambda: False)
    logs = {}
    for name in ("api", "worker"):
        logs[name] = tmp_path / f"{name}.log"
        logs[name].write_text(f"2026-12-11 10:00:01 INFO {name} started trace_id=t-1\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    engine = AtandraApp()
    engine._stop.set()
    engine._thread.join(timeout=2)
    engine.registry = ProviderRegistry(tmp_path / "providers.json")
    ops = LocalOperations(engine, logs, {"api-repo": repo}, tmp_path / "state")
    yield ops
    ops.close()
    engine.close()


def run(ops, action, form):
    pending = ops.prepare(action, form)
    ops.decide(pending["id"], "approve")
    for _ in range(200):
        record = ops.review(pending["id"])
        if record["status"] not in {"pending", "executing"}:
            return pending, record
        time.sleep(0.02)
    raise AssertionError("the action did not finish")


def test_a_project_is_built_and_opened_through_reviewed_actions(operations):
    pending, done = run(operations, "project_create", {"name": "Checkout", "source_id": "api"})
    assert pending["review"]["name"] == "Checkout"
    assert done["status"] == "succeeded"
    _, done = run(operations, "project_source_add", {"project_id": "checkout", "kind": "file", "source_id": "worker"})
    assert done["status"] == "succeeded"
    pending, done = run(operations, "project_open", {"project_id": "checkout"})
    assert pending["review"]["sources"] == ["log file api", "log file worker"]
    assert done["status"] == "succeeded" and done["result"]["sources"] == 2
    assert operations.engine.project == "checkout"
    assert [path for path, _ in [(str(c.path), n) for c, n in operations.engine.pipeline.secondaries]] == [
        str(operations.sources["worker"])]
    state = operations.state()
    assert [project["id"] for project in state["projects"]] == ["checkout"]


def test_fixes_use_the_repository_linked_to_the_open_project(operations):
    run(operations, "project_create", {"name": "Checkout", "source_id": "api"})
    run(operations, "project_open", {"project_id": "checkout"})
    # One configured repository is used even before it is linked.
    assert operations.project_repo() == "api-repo"
    _, done = run(operations, "project_repo_link", {"project_id": "checkout", "repo_id": "api-repo"})
    assert done["status"] == "succeeded"
    assert operations.projects.default_repo("checkout") == "api-repo"
    pending = operations.prepare("analyze", {})
    assert pending["review"]["parameters"]["repo_id"] == "api-repo"


def test_a_change_that_cannot_be_made_is_refused_before_review(operations):
    from fastapi import HTTPException
    run(operations, "project_create", {"name": "Empty"})
    with pytest.raises(HTTPException, match="Add a source"):
        operations.prepare("project_open", {"project_id": "empty"})
    with pytest.raises(HTTPException, match="configured connector"):
        operations.prepare("project_source_add", {"project_id": "empty", "kind": "connector", "connector": "nope"})
    with pytest.raises(HTTPException, match="exact project id"):
        operations.prepare("project_remove", {"project_id": "empty", "confirm_name": "other"})


def test_watching_a_file_directly_still_makes_it_a_project_and_reopens_after_restart(operations):
    _, done = run(operations, "attach_source", {"source_id": "api"})
    assert done["status"] == "succeeded"
    assert operations.projects.get("api")["sources"] == [{"kind": "file", "ref": "api", "service": ""}]
    operations.detach()
    operations._remember_watching("", "", "api")
    assert operations.resume_watching()["ok"] is True
    assert operations.engine.project == "api"
