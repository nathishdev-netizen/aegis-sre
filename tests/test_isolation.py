"""The test run stays inside its own sandbox: conftest.py sets it up, these
tests fail loudly if it ever stops working."""

import os
import socket
from pathlib import Path

import pytest


def test_tests_use_their_own_data_folder_not_the_developers():
    from atandra.l3_storage.store import ATANDRA_HOME

    data = Path(os.environ["ATANDRA_DATA_DIR"]).resolve()
    assert ATANDRA_HOME.resolve() == data
    for real in (Path.home() / ".atandra", Path.home() / ".aegis"):
        assert data != real.resolve()


def test_tests_cannot_reach_the_network():
    with pytest.raises(ConnectionRefusedError, match="may not reach the network"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)   # TEST-NET-1


def test_tests_can_still_reach_a_local_server():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        socket.create_connection(server.getsockname(), timeout=1).close()
    finally:
        server.close()


def test_the_real_claude_code_cli_is_never_used(monkeypatch):
    from atandra.l7_reasoning import claude_code

    monkeypatch.delenv("CLAUDE_BIN", raising=False)
    assert claude_code.binary() is None


def test_fast_test_timings_live_in_the_configured_data_folder(tmp_path, monkeypatch):
    from atandra.l8_action import fasttests

    monkeypatch.setenv("ATANDRA_DATA_DIR", str(tmp_path / "data"))
    path = fasttests.cache_path(tmp_path / "repo", tmp_path / "repo" / "tests")
    assert path.parent == tmp_path / "data" / "timings"
