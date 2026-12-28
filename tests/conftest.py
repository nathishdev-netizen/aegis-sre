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

import os  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_environment():
    """Undo environment changes a test makes directly, such as a placeholder
    model key, so a later test does not see a model that is not there."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)
