#!/usr/bin/env python3
"""Install/start the dashboard stack locally, or deploy it with Docker Compose."""

import argparse
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import load_env  # noqa: E402

PYTHON = ROOT / ".venv/bin/python"


def run(command):
    subprocess.run([str(arg) for arg in command], cwd=ROOT, check=True)


def configure(server=False):
    path = ROOT / ".env"
    if not path.exists():
        path.write_text((ROOT / ".env.example").read_text())
    path.chmod(0o600)
    load_env()
    additions = {}
    for key in ("ATANDRA_OPERATOR_TOKEN", "ATANDRA_GATEWAY_TOKEN"):
        if not os.environ.get(key):
            additions[key] = secrets.token_urlsafe(32)
    if not os.environ.get("ATANDRA_DATA_DIR"):
        additions["ATANDRA_DATA_DIR"] = str(ROOT / "private/stack-data")
    if not os.environ.get("ATANDRA_AUTH_ENABLED"):
        additions["ATANDRA_AUTH_ENABLED"] = "true"
    if os.environ.get("ATANDRA_AUTH_ENABLED", additions.get("ATANDRA_AUTH_ENABLED")) == "true":
        if not os.environ.get("ATANDRA_INITIAL_ADMIN_EMAIL"):
            additions["ATANDRA_INITIAL_ADMIN_EMAIL"] = "admin@localhost"
        if not os.environ.get("ATANDRA_INITIAL_ADMIN_PASSWORD"):
            additions["ATANDRA_INITIAL_ADMIN_PASSWORD"] = secrets.token_urlsafe(20)
    if "ATANDRA_AGENT_SOURCES" not in os.environ:
        additions["ATANDRA_AGENT_SOURCES"] = '{"shipyard":"examples/shipyard.log"}'
    if server:
        if "ATANDRA_DOCKER_SOURCES" not in os.environ:
            additions["ATANDRA_DOCKER_SOURCES"] = '{"shipyard":"/opt/atandra/examples/shipyard.log"}'
        if "ATANDRA_DOCKER_REPOS" not in os.environ:
            additions["ATANDRA_DOCKER_REPOS"] = "{}"
    if additions:
        # Replace empty settings in place; duplicate .env entries have different semantics across parsers.
        lines = path.read_text().splitlines()
        for key, value in additions.items():
            lines = [line for line in lines if line.partition("=")[0].strip() != key]
            lines.append(f"{key}={value}")
        path.write_text("\n".join(lines) + "\n")
        os.environ.update(additions)
        if "ATANDRA_INITIAL_ADMIN_PASSWORD" in additions:
            print(f"Initial Atandra admin: {os.environ['ATANDRA_INITIAL_ADMIN_EMAIL']} (temporary password is saved in {path})", flush=True)
    operator, gateway = (os.environ[key] for key in ("ATANDRA_OPERATOR_TOKEN", "ATANDRA_GATEWAY_TOKEN"))
    if min(len(operator), len(gateway)) < 32 or operator == gateway:
        raise RuntimeError("Set two different tokens of at least 32 characters in .env.")
    if server:
        directory = ROOT / "private/deploy"
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o700)
        login = directory / "login.txt"
        login.touch(mode=0o600, exist_ok=True)
        login.chmod(0o600)
        login.write_text(f"Email: {os.environ['ATANDRA_INITIAL_ADMIN_EMAIL']}\nTemporary password: {os.environ['ATANDRA_INITIAL_ADMIN_PASSWORD']}\n")
        (ROOT / "private/docker-input").mkdir(parents=True, exist_ok=True)
        print(f"Initial Atandra login saved to {login}; the temporary password must be changed at first sign-in.", flush=True)


def prerequisites():
    if sys.version_info < (3, 10):
        raise RuntimeError("Install Python 3.10 or newer.")
    if not shutil.which("node") or not shutil.which("npm"):
        raise RuntimeError("Install Node.js 24+ (including npm), then run this command again.")
    version = subprocess.check_output(["node", "--version"], text=True).strip()
    if int(version.lstrip("v").split(".")[0]) < 24:
        raise RuntimeError(f"Node.js 24+ is required; found {version}.")


def setup():
    prerequisites()
    configure()
    if not PYTHON.exists():
        run([sys.executable, "-m", "venv", ROOT / ".venv"])
    pip = subprocess.run([str(PYTHON), "-m", "pip", "--version"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    if pip.returncode:
        run([PYTHON, "-m", "ensurepip", "--upgrade"])
    run([PYTHON, "-m", "pip", "install", "-e", ".[agent]", "-r", "requirements.txt"])
    run(["npm", "ci", "--prefix", "gateway"])
    run(["npm", "ci", "--prefix", "frontend"])
    print("Setup complete. Start with: python3 scripts/stack.py local", flush=True)


def wait_ready(url, process, token=""):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"A service exited during startup ({process.returncode}). See output above.")
        try:
            request = Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
            with urlopen(request, timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Startup timed out at {url}. See output above.")


def local():
    prerequisites()
    configure()
    ports = [int(os.environ.get("ATANDRA_AGENT_PORT", "8601")),
             int(os.environ.get("ATANDRA_GATEWAY_PORT", "8200")),
             int(os.environ.get("ATANDRA_FRONTEND_PORT", "5173"))]
    if len(set(ports)) != len(ports):
        raise RuntimeError("Python, gateway and frontend ports must be different.")
    if os.environ.get("ATANDRA_GATEWAY_HOST", "127.0.0.1") != "127.0.0.1" or os.environ.get("ATANDRA_AGENT_URL"):
        raise RuntimeError("For local mode, unset ATANDRA_AGENT_URL and leave ATANDRA_GATEWAY_HOST at 127.0.0.1.")
    for port in ports:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                raise RuntimeError(f"Port {port} is already in use. Stop the existing service first.") from None
    if (not PYTHON.exists() or not (ROOT / "gateway/node_modules").exists()
            or not (ROOT / "frontend/node_modules").exists()):
        setup()
    else:
        installed = subprocess.run([str(PYTHON), "-c", "import pip, uvicorn, fastapi, ag_ui, openai, dotenv"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if installed.returncode:
            setup()
    children = []

    def start(command):
        process = subprocess.Popen([str(arg) for arg in command], cwd=ROOT, start_new_session=True,
                                   env={**os.environ, "PYTHONUNBUFFERED": "1"})
        children.append(process)
        return process

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        python = start([PYTHON, "-m", "uvicorn", "atandra.agui:create_app", "--factory",
                        "--host", "127.0.0.1", "--port", ports[0]])
        # Connector restoration holds the operations lock; dashboard state can return 409
        # while the HTTP service is already ready to accept gateway/frontend connections.
        wait_ready(f"http://127.0.0.1:{ports[0]}/internal/healthz", python,
                   os.environ["ATANDRA_GATEWAY_TOKEN"])
        gateway = start(["node", "--env-file=.env", "gateway/server.ts"])
        wait_ready(f"http://127.0.0.1:{ports[1]}/healthz", gateway)
        frontend = start(["npm", "run", "dev", "--prefix", "frontend"])
        wait_ready(f"http://127.0.0.1:{ports[2]}", frontend)
        print(f"\nOpen http://127.0.0.1:{ports[2]} — Ctrl-C stops all three services.\n", flush=True)
        while True:
            for child in children:
                if child.poll() is not None:
                    raise RuntimeError(f"A service stopped ({child.returncode}). See output above.")
            time.sleep(0.5)
    finally:
        # Kill process groups, including Vite/npm children, without touching other running services.
        signal.signal(signal.SIGTERM, previous)
        for child in reversed(children):
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for child in children:
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


def server():
    if not shutil.which("docker"):
        raise RuntimeError("Install Docker Engine and the Docker Compose plugin first.")
    run(["docker", "compose", "version"])
    configure(server=True)
    run(["docker", "compose", "up", "--build", "--detach", "--wait", "--wait-timeout", "180"])
    port = os.environ.get("ATANDRA_WEB_PORT", "8080")
    print(f"Open http://127.0.0.1:{port}. Initial Atandra login is in private/deploy/login.txt.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["setup", "local", "server"])
    args = parser.parse_args()
    try:
        {"setup": setup, "local": local, "server": server}[args.command]()
    except KeyboardInterrupt:
        print("\nStopped.")
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Setup/start failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
