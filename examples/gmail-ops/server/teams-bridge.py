#!/usr/bin/env python3
"""Microsoft Teams -> gmail-ops team -> Teams.

A Teams *outgoing webhook* sends every "@Aegis <question>" in the team to
this bridge. The bridge:

  1. checks the HMAC signature Teams puts on the request (so only Teams, for
     this webhook, can call it) and that the sender is an allowed user;
  2. answers within Teams' 5-second limit with "Looking into it...";
  3. runs the same agent team as Remote Control, headless:
     `claude -p "<question>"` in the gmail-ops workspace;
  4. posts the answer back into the channel through a Teams *Workflow*
     ("Send webhook alerts to a channel") as an Adaptive Card.

One question runs at a time; others wait in a queue. Standard library only.

Config, from the environment (systemd loads /etc/aegis/teams.env, mode 600):
  TEAMS_HMAC_SECRET    the security token Teams shows once when the outgoing
                       webhook is created (base64)
  TEAMS_POST_URL       the Workflow's webhook link
  TEAMS_ALLOWED_USERS  comma-separated Teams user ids (aadObjectId) allowed
                       to ask; empty = nobody (the bridge replies with the
                       sender's id so it can be added)
  TEAMS_BIND           default 127.0.0.1:3030
  GMAIL_OPS_DIR        default ~/gmail-ops
  CLAUDE_BIN           default ~/.local/bin/claude
  CLAUDE_TIMEOUT       seconds per question, default 900
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("teams-bridge")

MAX_BODY = 256 * 1024
MAX_CARD_TEXT = 20_000          # Teams rejects cards much past ~28 KB
MAX_QUEUE = 5


# ---------------------------------------------------------------- pure parts

def verify_hmac(body: bytes, auth_header: str, secret_b64: str) -> bool:
    """Teams signs the raw body: 'HMAC ' + base64(HMAC-SHA256(b64decode(secret), body))."""
    if not secret_b64 or not auth_header.startswith("HMAC "):
        return False
    try:
        key = base64.b64decode(secret_b64)
    except ValueError:
        return False
    expected = base64.b64encode(hmac.new(key, body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected, auth_header[5:].strip())


_TAG = re.compile(r"<[^>]+>")
_AT = re.compile(r"<at>.*?</at>", re.IGNORECASE | re.DOTALL)


def question_from(text: str) -> str:
    """'<at>Aegis</at> why did X&nbsp;fail?' -> 'why did X fail?'"""
    text = _AT.sub(" ", text or "")
    text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", text, flags=re.IGNORECASE)
    text = html.unescape(_TAG.sub("", text)).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def allowed_users(raw: str) -> set[str]:
    return {part.strip().lower() for part in (raw or "").split(",") if part.strip()}


def sender_of(activity: dict) -> tuple[str, str]:
    sender = activity.get("from") or {}
    return (str(sender.get("aadObjectId") or "").lower(), str(sender.get("name") or ""))


def answer_card(question: str, answer: str, asker: str, seconds: float, failed: bool = False) -> dict:
    """Workflow payload: one Adaptive Card with the question and the answer."""
    if len(answer) > MAX_CARD_TEXT:
        answer = answer[:MAX_CARD_TEXT] + "\n\n…(answer cut to fit Teams)"
    header = "Aegis could not answer" if failed else "Aegis"
    body = [
        {"type": "TextBlock", "text": header, "weight": "Bolder", "size": "Medium",
         "color": "Attention" if failed else "Default"},
        {"type": "TextBlock", "text": f"**Q ({asker}):** {question}", "wrap": True,
         "isSubtle": True, "spacing": "Small"},
        {"type": "TextBlock", "text": answer, "wrap": True, "spacing": "Medium"},
        {"type": "TextBlock", "text": f"{seconds:.0f}s · gmail-ops team", "isSubtle": True,
         "size": "Small", "spacing": "Medium"},
    ]
    return {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": {
                "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                "type": "AdaptiveCard", "version": "1.4", "msteams": {"width": "Full"},
                "body": body,
            },
        }],
    }


def reply(text: str) -> bytes:
    """The synchronous answer to the outgoing webhook (shown as a thread reply)."""
    return json.dumps({"type": "message", "text": text}).encode()


# ---------------------------------------------------------------- side effects

def run_team(question: str) -> tuple[str, bool]:
    workdir = os.environ.get("GMAIL_OPS_DIR", str(Path.home() / "gmail-ops"))
    claude = os.environ.get("CLAUDE_BIN", str(Path.home() / ".local/bin/claude"))
    timeout = int(os.environ.get("CLAUDE_TIMEOUT", "900"))
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                        "TEAMS_HMAC_SECRET", "TEAMS_POST_URL")}
    try:
        done = subprocess.run(
            [claude, "-p", question, "--output-format", "json"],
            cwd=workdir, env=env, capture_output=True, text=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return f"Stopped after {timeout}s without an answer. Try a narrower question.", True
    except OSError as exc:
        return f"Could not start Claude Code: {exc}", True
    try:
        out = json.loads(done.stdout)
        return str(out.get("result") or "(empty answer)"), bool(out.get("is_error"))
    except ValueError:
        detail = (done.stderr or done.stdout or "").strip()[-1500:]
        return f"Claude Code exited with {done.returncode}.\n\n{detail}", True


def post_to_teams(payload: dict) -> None:
    url = os.environ["TEAMS_POST_URL"]
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        log.info("posted answer: HTTP %s", response.status)


JOBS: "queue.Queue[tuple[str, str]]" = queue.Queue(maxsize=MAX_QUEUE)


def worker() -> None:
    while True:
        question, asker = JOBS.get()
        started = time.monotonic()
        log.info("running: %s", question[:200])
        answer, failed = run_team(question)
        took = time.monotonic() - started
        log.info("finished in %.0fs (error=%s)", took, failed)
        try:
            post_to_teams(answer_card(question, answer, asker, took, failed))
        except Exception:  # noqa: BLE001 - keep the worker alive
            log.exception("could not post the answer to Teams")
        JOBS.task_done()


class Handler(BaseHTTPRequestHandler):
    server_version = "aegis-teams-bridge"

    def log_message(self, fmt, *args):  # route http.server's access log to logging
        log.debug(fmt, *args)

    def _send(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200, b'{"ok": true}')

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._send(413)
        body = self.rfile.read(length)
        if not verify_hmac(body, self.headers.get("Authorization", ""),
                           os.environ.get("TEAMS_HMAC_SECRET", "")):
            log.warning("rejected: bad or missing HMAC signature")
            return self._send(401)
        try:
            activity = json.loads(body)
        except ValueError:
            return self._send(400)

        user_id, name = sender_of(activity)
        if user_id not in allowed_users(os.environ.get("TEAMS_ALLOWED_USERS", "")):
            log.warning("refused sender %s (%s)", name, user_id)
            return self._send(200, reply(
                f"Sorry {name or 'there'}, Aegis only answers its owner. "
                f"(Your Teams id is {user_id or 'unknown'}.)"))

        question = question_from(activity.get("text", ""))
        if not question:
            return self._send(200, reply("Ask me something after @Aegis, e.g. "
                                         "\"@Aegis is the system healthy right now?\""))
        try:
            JOBS.put_nowait((question, name or "you"))
        except queue.Full:
            return self._send(200, reply("I'm busy with several questions already - "
                                         "please ask again in a few minutes."))
        ahead = JOBS.qsize() - 1
        note = f" ({ahead} question(s) ahead of yours)" if ahead > 0 else ""
        self._send(200, reply(f"Looking into it{note} - the answer will be posted here "
                              "in a minute or two."))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for name in ("TEAMS_HMAC_SECRET", "TEAMS_POST_URL"):
        if not os.environ.get(name):
            raise SystemExit(f"teams-bridge: {name} is not set (see /etc/aegis/teams.env)")
    if not allowed_users(os.environ.get("TEAMS_ALLOWED_USERS", "")):
        log.warning("TEAMS_ALLOWED_USERS is empty: every sender is refused and told their id")
    host, _, port = os.environ.get("TEAMS_BIND", "127.0.0.1:3030").rpartition(":")
    threading.Thread(target=worker, daemon=True).start()
    log.info("listening on %s:%s", host, port)
    ThreadingHTTPServer((host, int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
