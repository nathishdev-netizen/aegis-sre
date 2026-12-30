"""Make the project root importable so tests run from any directory."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# A developer's .env (sign-in on, a model provider chosen) must not decide what
# the tests see. app.config reads it on import, so the skip has to be in place
# first; any other file still loads, for the tests that check loading.
import dotenv  # noqa: E402

_load_dotenv = dotenv.load_dotenv
_DEVELOPER_ENV = (PROJECT_ROOT / ".env").resolve()


def _skip_developer_env(dotenv_path=None, *args, **kwargs):
    if dotenv_path is not None and Path(dotenv_path).resolve() == _DEVELOPER_ENV:
        return False
    return _load_dotenv(dotenv_path, *args, **kwargs)


dotenv.load_dotenv = _skip_developer_env

import ipaddress  # noqa: E402
import os  # noqa: E402
import socket  # noqa: E402
import tempfile  # noqa: E402

import pytest  # noqa: E402

# Tests never touch the developer's real data folder (~/.atandra, which may
# link to ~/.aegis). The store reads ATANDRA_DATA_DIR once on import, so this
# has to be set before any test module imports atandra.
for _key in ("AEGIS_DATA_DIR", "ATANDRA_DATA_DIR"):
    os.environ.pop(_key, None)
os.environ["ATANDRA_DATA_DIR"] = tempfile.mkdtemp(prefix="atandra-tests-")

# Tests never call a paid model. A key exported in the shell would otherwise
# reach a real provider; tests that need one set a placeholder themselves.
for _key in [key for key in os.environ
             if key.endswith("_API_KEY") or key in {"ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}]:
    os.environ.pop(_key, None)


def _loopback(address) -> bool:
    if not isinstance(address, tuple):      # a Unix socket path
        return True
    host = str(address[0])
    if host in {"localhost", ""}:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


_connect, _connect_ex = socket.socket.connect, socket.socket.connect_ex


def _guarded(original):
    def connect(self, address):
        if not _loopback(address):
            raise ConnectionRefusedError(
                f"tests may not reach the network ({address[0]}): fake the call instead")
        return original(self, address)
    return connect


# Only this machine is reachable: local test servers work, providers do not.
socket.socket.connect = _guarded(_connect)
socket.socket.connect_ex = _guarded(_connect_ex)


@pytest.fixture(autouse=True, scope="session")
def _no_real_session_file():
    """The v1 runtime remembers its last source in ~/.loganalyst-session.json.
    Tests attach throwaway files, which would replace the developer's own."""
    from app.core.state import RuntimeState

    original = RuntimeState._SESSION_FILE
    RuntimeState._SESSION_FILE = Path(os.environ["ATANDRA_DATA_DIR"]) / "loganalyst-session.json"
    yield
    RuntimeState._SESSION_FILE = original


@pytest.fixture(autouse=True)
def _no_real_claude_code(monkeypatch):
    """Use the Claude Code CLI only when a test names a fake one in CLAUDE_BIN;
    the real one on PATH would spend the developer's subscription."""
    from atandra.l7_reasoning import claude_code

    def binary():
        candidate = os.environ.get("CLAUDE_BIN")
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
        return None

    monkeypatch.setattr(claude_code, "binary", binary)


@pytest.fixture(autouse=True)
def _restore_environment():
    """Undo environment changes a test makes directly, such as a placeholder
    model key, so a later test does not see a model that is not there."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)
