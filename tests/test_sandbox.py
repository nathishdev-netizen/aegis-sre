"""Code a model wrote runs boxed in: no network, writes only where it was told
to, and none of the operator's credentials. These run the real sandbox
(sandbox-exec on macOS, bubblewrap on Linux) and skip where neither exists."""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from atandra.l8_action import runner
from atandra.l8_action.runner import isolated

PROBE = textwrap.dedent("""
    import socket, sys
    from pathlib import Path
    box, secret, outside = (Path(arg) for arg in sys.argv[1:4])
    def attempt(name, action):
        try:
            action()
            print(name, "allowed")
        except Exception:
            print(name, "blocked")
    attempt("write-box", lambda: (box / "ok.txt").write_text("x"))
    attempt("write-outside", lambda: (outside / "planted.txt").write_text("x"))
    attempt("read-secret", lambda: (secret / "id_rsa").read_text())
    attempt("network", lambda: socket.create_connection(("192.0.2.1", 443), timeout=2))
""")


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("PRIVATE")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    # pytest's tmp_path is itself under the temp folder, which sandboxed code
    # may write to; without this every "outside" path would be writable.
    monkeypatch.setattr(runner, "_temp_dirs", lambda: [])
    return home


def run_probe(tmp_path, home):
    outside = home / "projects"
    outside.mkdir()
    box = tmp_path / "box"
    box.mkdir()
    probe = box / "probe.py"
    probe.write_text(PROBE)
    command, how = isolated([sys.executable, str(probe), str(box), str(home / ".ssh"),
                             str(outside)], writable=[box])
    if how not in {"sandbox-exec", "bwrap"}:
        pytest.skip(f"no full sandbox on this machine ({how or 'none'})")
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    results = dict(line.split() for line in done.stdout.split("\n") if line.strip())
    return results, box, outside


def test_sandboxed_code_writes_only_inside_its_box(tmp_path, fake_home):
    results, box, outside = run_probe(tmp_path, fake_home)
    assert results["write-box"] == "allowed" and (box / "ok.txt").exists()
    assert results["write-outside"] == "blocked"
    assert not (outside / "planted.txt").exists()


def test_sandboxed_code_cannot_read_credentials_or_reach_the_network(tmp_path, fake_home):
    results, _, _ = run_probe(tmp_path, fake_home)
    assert results["read-secret"] == "blocked"
    assert results["network"] == "blocked"


def test_the_sandbox_copy_leaves_the_real_env_file_behind():
    names = [".env", ".env.local", ".env.production", ".env.example", ".env.sample", "app.py"]
    skipped = runner._copy_ignore("/repo", names)
    assert {".env", ".env.local", ".env.production"} <= skipped
    assert not {".env.example", ".env.sample", "app.py"} & skipped


def test_a_network_only_fallback_is_reported_as_such(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(runner, "_bwrap_works", lambda: False)
    monkeypatch.setattr(runner.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(runner.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0))
    command, how = isolated(["python", "x.py"])
    assert how == "unshare" and command[:2] == ["unshare", "-rn"]
