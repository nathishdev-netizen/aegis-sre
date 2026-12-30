"""Bootstrap configuration must preserve existing deployments and keep credentials private."""

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import MagicMock
from urllib.error import HTTPError

from app.config import load_env

spec = importlib.util.spec_from_file_location("stack", Path(__file__).resolve().parents[1] / "scripts/stack.py")
stack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stack)


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / ".env.example").write_text("ATANDRA_OPERATOR_TOKEN=\nATANDRA_GATEWAY_TOKEN=\n")
        for context in (patch.object(stack, "ROOT", self.root), patch.dict(os.environ, {}, clear=True),
                        patch.object(stack, "load_env", lambda: load_env(self.root / ".env"))):
            context.start()
            self.addCleanup(context.stop)

    def test_first_setup_fills_empty_keys_once_and_does_not_rotate_on_restart(self):
        stack.configure()
        path = self.root / ".env"
        first = path.read_text()
        self.assertEqual(first.count("ATANDRA_OPERATOR_TOKEN="), 1)
        self.assertEqual(first.count("ATANDRA_GATEWAY_TOKEN="), 1)
        self.assertGreaterEqual(len(os.environ["ATANDRA_OPERATOR_TOKEN"]), 32)
        self.assertNotEqual(os.environ["ATANDRA_OPERATOR_TOKEN"], os.environ["ATANDRA_GATEWAY_TOKEN"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        stack.configure()
        self.assertEqual(path.read_text(), first)

    def test_existing_credentials_and_source_paths_survive_server_setup(self):
        path = self.root / ".env"
        path.write_text('ATANDRA_OPERATOR_TOKEN=' + 'a' * 40 + '\nATANDRA_GATEWAY_TOKEN=' + 'b' * 40
                        + '\nATANDRA_AGENT_SOURCES={"real":"/srv/real.log"}\nOPENAI_API_KEY=keep-me\n')
        stack.configure(server=True)
        self.assertEqual(os.environ["ATANDRA_OPERATOR_TOKEN"], "a" * 40)
        self.assertEqual(os.environ["ATANDRA_AGENT_SOURCES"], '{"real":"/srv/real.log"}')
        self.assertIn("OPENAI_API_KEY=keep-me", path.read_text())
        self.assertIn("/opt/atandra/examples/shipyard.log", os.environ["ATANDRA_DOCKER_SOURCES"])
        login = self.root / "private/deploy/login.txt"
        self.assertEqual(login.stat().st_mode & 0o777, 0o600)
        self.assertIn(os.environ["ATANDRA_INITIAL_ADMIN_PASSWORD"], login.read_text())

    def test_invalid_existing_tokens_fail_instead_of_silently_rotating(self):
        (self.root / ".env").write_text("ATANDRA_OPERATOR_TOKEN=short\nATANDRA_GATEWAY_TOKEN=short\n")
        with self.assertRaisesRegex(RuntimeError, "different tokens"):
            stack.configure()
        self.assertEqual(os.environ["ATANDRA_OPERATOR_TOKEN"], "short")

    def test_setup_repairs_missing_pip_and_installs_api_and_model_dependencies(self):
        python = self.root / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        with patch.object(stack, "PYTHON", python), patch.object(stack, "prerequisites"), \
                patch.object(stack, "run") as run, patch.object(stack.subprocess, "run") as check_pip:
            check_pip.return_value.returncode = 1
            stack.setup()
        self.assertEqual(run.call_args_list[0].args[0], [python, "-m", "ensurepip", "--upgrade"])
        self.assertEqual(run.call_args_list[1].args[0],
                         [python, "-m", "pip", "install", "-e", ".[agent]", "-r", "requirements.txt"])
        self.assertEqual(run.call_args_list[2].args[0], ["npm", "ci", "--prefix", "gateway"])
        self.assertEqual(run.call_args_list[3].args[0], ["npm", "ci", "--prefix", "frontend"])

    def test_local_starts_every_service_while_dashboard_state_is_busy(self):
        python = self.root / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        for folder in ("gateway/node_modules", "frontend/node_modules"):
            (self.root / folder).mkdir(parents=True)
        os.environ["ATANDRA_OPERATOR_TOKEN"] = "a" * 40
        os.environ["ATANDRA_GATEWAY_TOKEN"] = "b" * 40
        requests = []

        def respond(request, timeout):
            requests.append(request)
            if request.full_url.endswith("/agent/state"):
                raise HTTPError(request.full_url, 409, "Restoring connector", {}, None)
            response = MagicMock()
            response.__enter__.return_value.status = 200
            return response

        processes = [MagicMock(pid=100 + index) for index in range(3)]
        for process in processes:
            process.poll.return_value = None
        with patch.object(stack, "PYTHON", python), patch.object(stack, "prerequisites"), \
                patch.object(stack.socket, "socket"), patch.object(stack.subprocess, "run") as dependencies, \
                patch.object(stack.subprocess, "Popen", side_effect=processes) as start, \
                patch.object(stack, "urlopen", side_effect=respond), \
                patch.object(stack.time, "sleep", side_effect=KeyboardInterrupt), \
                patch.object(stack.os, "killpg") as terminate:
            dependencies.return_value.returncode = 0
            with self.assertRaises(KeyboardInterrupt):
                stack.local()
        self.assertEqual(start.call_count, 3)
        self.assertEqual([request.full_url for request in requests], [
            "http://127.0.0.1:8601/internal/healthz", "http://127.0.0.1:8200/healthz", "http://127.0.0.1:5173"])
        # The service health check uses the gateway's credential, not the operator's.
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer " + "b" * 40)
        self.assertEqual(terminate.call_count, 3)
        for process in processes:
            process.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
