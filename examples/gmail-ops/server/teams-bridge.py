#!/usr/bin/env python3
"""Microsoft Teams <-> the gmail-ops agent team, live.

A Teams *outgoing webhook* sends every "@Atandra <question>" in the team to
this bridge. The bridge:

  1. checks Teams' HMAC signature and that the sender is an allowed user;
  2. answers within Teams' 5-second limit ("Looking into it...");
  3. runs the agent team headless - `claude -p` in the gmail-ops workspace,
     streaming its events - and, while it works, posts what each agent is
     doing ("logs-investigator started...", "system-state done in 12s")
     as replies in the question's thread;
  4. posts the answer in the thread as a card: verdict and next step on
     top, full details behind "Show details", and which agents were used.

Each Teams thread is one conversation: an @Atandra reply inside a thread
resumes that thread's Claude session, so follow-ups keep their context.
One question runs at a time; others wait in a short queue.

Posting goes through a Teams *Workflow* webhook. Every payload carries
`thread_id` + `card` for a workflow that replies in a thread, and also the
standard `attachments` form, so an unmodified "Send webhook alerts to a
channel" workflow still posts (as new channel messages, without progress).

Config (systemd loads /etc/atandra/teams.env, mode 600):
  TEAMS_HMAC_SECRET     security token shown when the outgoing webhook was made
  TEAMS_POST_URL        the Workflow's webhook link
  TEAMS_ALLOWED_USERS   comma-separated Teams user ids (aadObjectId)
  TEAMS_THREAD_REPLIES  1 once the workflow replies in threads: enables the
                        live progress posts (default 0)
  TEAMS_BIND            default 127.0.0.1:3030
  GMAIL_OPS_DIR         default ~/gmail-ops
  CLAUDE_BIN            default ~/.local/bin/claude
  CLAUDE_TIMEOUT        seconds per question, default 900
  PROGRESS_EVERY        seconds between progress posts, default 8
  SESSIONS_FILE         default ~/.atandra-teams/sessions.json
  Code-fix approvals (optional; see fixes.py): TEAMS_APPROVAL_URL,
  APPROVAL_SECRET, PUBLIC_BASE_URL, GITHUB_TOKEN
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
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixes  # noqa: E402  - senior-approved code fixes (fixes.py, same folder)

log = logging.getLogger("teams-bridge")

MAX_BODY = 256 * 1024
MAX_CARD_TEXT = 18_000          # Teams rejects cards much past ~28 KB
MAX_QUEUE = 5
SESSION_TTL = 7 * 24 * 3600
DETAILS_MARKER = "---DETAILS---"

AGENT_ICONS = {
    "logs-investigator": "📜",
    "system-state": "📊",
    "code-reader": "💻",
    "email-inspector": "🌐",
}

# Appended to the lead's instructions for Teams only; the browser (Remote
# Control) keeps the full format from CLAUDE.md.
TEAMS_STYLE = f"""You are answering in Microsoft Teams. Readers scan, they do not read.
Format your FINAL answer exactly like this and nothing else:

Line 1: a status emoji and a headline of at most 12 words.
  ✅ healthy / working as designed   ⚠️ a problem that needs action
  ❌ broken / failed                  ❔ unknown
Then 2 to 6 bullet lines, each "- Label: value", value at most 20 words.
  For a problem use these labels, in this order:
    - What: the fact, with ids and times
    - Impact: who or what is affected
    - Cause: the reason, or "unknown - <what would settle it>"
    - Fix: the one action, and who owns it ("none needed" if nothing to do)
  For a lookup ("what is open", "list", "status of") use one bullet per item,
  label = the id (e.g. TBR-2026-00524), value = the short state.
Then a line containing only {DETAILS_MARKER}
Then the details, also as short bullets under these bold headings, skipping
empty ones: **Timeline** (time · service · what), **Evidence** (log lines,
tool results, file:line), **Code** (file:line and what it does).

Style rules:
- Facts only, no filler. Never write "It appears", "Great question", "Let me",
  "In summary", "Overall", "I hope", or restate the question.
- Use real ids (TBR-…, AAQ-…, gmail_message_id) and times. Never guess: write "unknown".
- No paragraphs, no tables in the first part.
- Mask personal data. Do not mention this format.
- If this message continues an earlier question in the same thread, answer
  the follow-up only.

Code fixes: only when the evidence shows a code bug AND you know the exact
change (file, function, what to change), end the whole message with:
{fixes.FIX_MARKER}
repo: agent or ms
title: at most 8 words
why: one line - the bug and its effect
change: the exact change - file path, function, old behaviour -> new behaviour
Do not add this block for config, data, CRM or UI problems, or when unsure.
You never make the change yourself; a senior engineer approves it first."""


# ======================================================== request parsing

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
_MESSAGE_ID = re.compile(r";messageid=(\d+)")


def _drop_mention(match: re.Match) -> str:
    """Remove a mention such as <at>Atandra</at>, but keep the text when Teams
    has wrapped more than a name in the tag (seen with rich-text messages)."""
    inner = html.unescape(_TAG.sub("", match.group(0)[4:-5])).strip()
    return " " if len(inner) <= 40 else " " + inner + " "


def question_from(text: str) -> str:
    """'<at>Atandra</at> why did X&nbsp;fail?' -> 'why did X fail?'"""
    text = _AT.sub(_drop_mention, text or "")
    text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", text, flags=re.IGNORECASE)
    text = html.unescape(_TAG.sub("", text)).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def allowed_users(raw: str) -> set[str]:
    return {part.strip().lower() for part in (raw or "").split(",") if part.strip()}


def sender_of(activity: dict) -> tuple[str, str]:
    sender = activity.get("from") or {}
    return (str(sender.get("aadObjectId") or "").lower(), str(sender.get("name") or ""))


def thread_root(activity: dict) -> str:
    """The id of the thread's first message: the conversation id carries it
    (';messageid=...') for a reply; for a new post it is the post itself."""
    conversation = str((activity.get("conversation") or {}).get("id") or "")
    match = _MESSAGE_ID.search(conversation)
    return match.group(1) if match else str(activity.get("id") or "")


# ======================================================== sessions per thread

class Sessions:
    """Teams thread id -> Claude session id, so follow-ups resume."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def get(self, thread: str) -> str | None:
        with self.lock:
            entry = self._load().get(thread)
        if entry and time.time() - entry.get("at", 0) < SESSION_TTL:
            return entry.get("session")
        return None

    def put(self, thread: str, session: str) -> None:
        if not thread or not session:
            return
        with self.lock:
            data = {k: v for k, v in self._load().items()
                    if time.time() - v.get("at", 0) < SESSION_TTL}
            data[thread] = {"session": session, "at": time.time()}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)


# ======================================================== following the team

def short_tool(name: str, tool_input: dict | None = None) -> str:
    """mcp__atandra__ms_workers -> ms_workers; Bash ./bin/code grep ... -> code grep."""
    if name.startswith("mcp__atandra__"):
        return name[len("mcp__atandra__"):]
    if name.startswith("mcp__playwright__browser_"):
        return "browser " + name[len("mcp__playwright__browser_"):]
    if name == "Bash" and tool_input:
        words = str(tool_input.get("command", "")).replace("./bin/", "").split()
        return " ".join(words[:2]) or "Bash"
    return name


@dataclass
class AgentRun:
    name: str
    task: str
    started: float
    finished: float | None = None
    tools: list[str] = field(default_factory=list)
    status: str = "running"


@dataclass
class Tracker:
    """Turns Claude Code's stream-json events into what the team is doing."""

    clock: Callable[[], float] = time.monotonic
    agents: dict[str, AgentRun] = field(default_factory=dict)   # by Agent tool_use id
    lead_tools: list[str] = field(default_factory=list)
    session_id: str = ""
    result: str = ""
    is_error: bool = False
    got_result: bool = False
    _pending: list[str] = field(default_factory=list)

    def feed(self, event: dict) -> None:
        kind, sub = event.get("type"), event.get("subtype")
        if event.get("session_id"):
            self.session_id = event["session_id"]

        if kind == "system" and sub == "task_started":
            name = str(event.get("subagent_type") or "agent")
            run = AgentRun(name, str(event.get("description") or ""), self.clock())
            self.agents[str(event.get("tool_use_id"))] = run
            self._pending.append(f"▶ {self.label(name)}: {run.task}")
        elif kind == "system" and sub == "task_notification":
            run = self.agents.get(str(event.get("tool_use_id")))
            if run and run.finished is None:
                run.finished = self.clock()
                run.status = str(event.get("status") or "completed")
                took = run.finished - run.started
                used = f" · used {', '.join(dict.fromkeys(run.tools))}" if run.tools else ""
                mark = "✅" if run.status == "completed" else "⚠️"
                self._pending.append(f"{mark} {self.label(run.name)} {run.status} in {took:.0f}s{used}")
        elif kind == "assistant":
            parent = event.get("parent_tool_use_id")
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                if block.get("name") in ("Agent", "Task"):
                    continue
                tool = short_tool(str(block.get("name")), block.get("input"))
                if parent and parent in self.agents:
                    self.agents[parent].tools.append(tool)
                elif not parent:
                    self.lead_tools.append(tool)
                    self._pending.append(f"🧭 **lead** checking {tool}")
        elif kind == "result":
            # Background agents make Claude Code emit a result per turn;
            # the last one is the final answer.
            self.got_result = True
            self.result = str(event.get("result") or "")
            self.is_error = bool(event.get("is_error"))

    @staticmethod
    def label(name: str) -> str:
        return f"{AGENT_ICONS.get(name, '🤖')} **{name}**"

    def take_progress(self) -> list[str]:
        lines, self._pending = self._pending, []
        return lines

    def used_summary(self) -> str:
        names = list(dict.fromkeys(run.name for run in self.agents.values()))
        parts = [f"{AGENT_ICONS.get(n, '🤖')} {n}" for n in names]
        if self.lead_tools and not names:
            parts.append("lead only")
        return " · ".join(parts) if parts else "lead only"


# ======================================================== cards

def split_answer(answer: str) -> tuple[str, str]:
    """(summary, details). Without the marker: first paragraph vs the rest."""
    if DETAILS_MARKER in answer:
        head, _, tail = answer.partition(DETAILS_MARKER)
        return head.strip(), tail.strip()
    paragraphs = answer.strip().split("\n\n", 1)
    return paragraphs[0].strip(), (paragraphs[1].strip() if len(paragraphs) > 1 else "")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n\n…(cut to fit Teams)"


def _plain(text: str, limit: int = 300) -> str:
    text = re.sub(r"[*_`#>|]", "", text).replace("\n", " ").strip()
    return text[:limit]


def _card(body: list, actions: list | None = None) -> dict:
    # fallbackText is what notifications, the activity feed and clients that
    # cannot draw the card show instead of "Card - access it on go.skype.com".
    first = next((b.get("text", "") for b in body if b.get("type") == "TextBlock"), "")
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard", "version": "1.4", "msteams": {"width": "Full"},
            "fallbackText": _plain(first) or "Atandra update",
            "speak": _plain(first) or "Atandra update",
            "body": body}
    if actions:
        card["actions"] = actions
    return card


def progress_card(lines: Iterable[str]) -> dict:
    return _card([{"type": "TextBlock", "text": "\n\n".join(lines), "wrap": True, "size": "Small"}])


_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+(?:\*\*)?([^:*]{1,40}?)(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+)$")
_HEADLINE_COLOR = {"✅": "Good", "⚠️": "Warning", "⚠": "Warning", "❌": "Attention", "❔": "Default"}


def summary_blocks(summary: str, failed: bool = False) -> list:
    """Headline, then 'Label: value' bullets as a two-column FactSet; any other
    line stays a plain bullet. Falls back to the text as it came."""
    lines = [line for line in summary.splitlines() if line.strip()]
    if not lines:
        return []
    headline = lines[0].strip().lstrip("#").strip()
    color = "Attention" if failed else next(
        (c for emoji, c in _HEADLINE_COLOR.items() if headline.startswith(emoji)), "Default")
    blocks = [{"type": "TextBlock", "text": _clip(headline, 400), "wrap": True,
               "size": "Large", "weight": "Bolder", "color": color}]
    facts, loose = [], []
    for line in lines[1:]:
        match = _BULLET.match(line)
        if match:
            facts.append({"title": match.group(1).strip(), "value": match.group(2).strip()})
        else:
            loose.append("- " + line.strip().lstrip("-•* ").strip())
    if facts:
        blocks.append({"type": "FactSet", "facts": facts[:12], "spacing": "Medium"})
    if loose:
        blocks.append({"type": "TextBlock", "text": _clip("\n".join(loose), 3000),
                       "wrap": True, "spacing": "Small"})
    return blocks


def answer_card(question: str, answer: str, tracker: Tracker, seconds: float,
                followup: bool, failed: bool = False) -> dict:
    summary, details = split_answer(answer)
    body = summary_blocks(summary, failed) + [
        {"type": "TextBlock", "wrap": True, "isSubtle": True, "size": "Small", "spacing": "Medium",
         "text": f"Agents: {tracker.used_summary()} · {seconds:.0f}s"
                 + (" · follow-up" if followup else "")},
    ]
    actions = None
    if details:
        actions = [{"type": "Action.ShowCard", "title": "Show details",
                    "card": _card([{"type": "TextBlock", "text": _clip(details, MAX_CARD_TEXT),
                                    "wrap": True}])}]
    return _card(body, actions)


def payload(card: dict, thread_id: str) -> dict:
    """For a thread-reply workflow (thread_id + card) and, as a fallback, for
    the stock 'post to channel' workflow (attachments)."""
    return {
        "thread_id": thread_id,
        "card": card,
        "card_json": json.dumps(card),
        "type": "message",
        "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                         "content": card}],
    }


def reply(text: str) -> bytes:
    """The synchronous answer to the outgoing webhook (shown in the thread)."""
    return json.dumps({"type": "message", "text": text}).encode()


# ======================================================== running the team

def claude_command(question: str, resume: str | None) -> list[str]:
    claude = os.environ.get("CLAUDE_BIN", str(Path.home() / ".local/bin/claude"))
    cmd = [claude, "-p", question, "--output-format", "stream-json", "--verbose",
           "--append-system-prompt", TEAMS_STYLE]
    if resume:
        cmd += ["--resume", resume]
    return cmd


def run_team(question: str, resume: str | None, tracker: Tracker,
             on_progress: Callable[[], None]) -> str:
    """Runs the team, feeding the tracker; returns stderr's tail for errors."""
    workdir = os.environ.get("GMAIL_OPS_DIR", str(Path.home() / "gmail-ops"))
    timeout = int(os.environ.get("CLAUDE_TIMEOUT", "900"))
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "TEAMS_HMAC_SECRET",
                        "TEAMS_POST_URL", "TEAMS_APPROVAL_URL", "APPROVAL_SECRET", "GITHUB_TOKEN")}
    proc = subprocess.Popen(claude_command(question, resume), cwd=workdir, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    killer = threading.Timer(timeout, proc.kill)
    killer.start()
    stderr_tail: list[str] = []
    drain = threading.Thread(target=lambda: stderr_tail.extend(proc.stderr), daemon=True)
    drain.start()
    try:
        for line in proc.stdout:
            try:
                tracker.feed(json.loads(line))
            except ValueError:
                continue
            on_progress()
        proc.wait()
    finally:
        killer.cancel()
        drain.join(timeout=2)
    if proc.returncode and not tracker.got_result:
        return f"Claude Code exited with {proc.returncode} (timeout {timeout}s?).\n\n" \
               + "".join(stderr_tail)[-1500:]
    return ""


def post_to_teams(body: dict, url: str | None = None) -> None:
    request = urllib.request.Request(url or os.environ["TEAMS_POST_URL"], data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        log.info("posted: HTTP %s", response.status)


def post_to_senior(body: dict) -> None:
    post_to_teams(body, os.environ["TEAMS_APPROVAL_URL"])


_STORE: list = []


def fix_store() -> "fixes.Store":
    if not _STORE:
        _STORE.append(fixes.Store(Path(os.environ.get(
            "PROPOSALS_DIR", str(Path.home() / ".atandra-teams/proposals")))))
    return _STORE[0]


def propose_fix(fields: dict, job: "Job", post: Callable[[dict], None],
                senior: Callable[[dict], None] = post_to_senior, drafter=fixes.draft) -> None:
    """Drafts the exact change and sends it to the senior for approval."""
    missing = fixes.configured()
    if missing:
        post(payload(fixes.notice_card(
            f"💡 Code fix suggested ({fields['title']}), but approvals are not set up.",
            [{"title": "Missing", "value": ", ".join(missing)}]), job.thread))
        return
    store = fix_store()
    proposal = store.new(fields, job.thread, job.asker)
    post(payload(fixes.notice_card(f"✍️ Writing the exact change: {proposal.title}",
                                   [{"title": "Repo", "value": proposal.repo_name}]), job.thread))
    proposal = drafter(proposal, store)
    if proposal.status != "pending":
        post(payload(fixes.notice_card("⚠️ Could not draft the fix - nothing was sent for approval.",
                                       [{"title": "Reason", "value": proposal.error}], "Warning"),
                     job.thread))
        return
    senior(payload(fixes.approval_card(proposal, os.environ["PUBLIC_BASE_URL"],
                                       os.environ["APPROVAL_SECRET"]), ""))
    post(payload(fixes.notice_card(
        "📨 Sent to your senior for approval. Nothing changes until they approve.",
        [{"title": "Change", "value": proposal.title},
         {"title": "Files", "value": ", ".join(proposal.files)},
         {"title": "Proposal", "value": proposal.id}]), job.thread))


def finish_decision(proposal: "fixes.Proposal", post: Callable[[dict], None] = post_to_teams,
                    senior: Callable[[dict], None] = post_to_senior, pusher=fixes.push_approved) -> None:
    """Runs after the senior confirms: push on approve, then tell both sides."""
    store = fix_store()
    if proposal.status == "rejected":
        card = fixes.notice_card(f"🚫 Rejected: {proposal.title}",
                                 [{"title": "Note", "value": proposal.decided_note or "-"},
                                  {"title": "Result", "value": "nothing was pushed"}])
    else:
        proposal = pusher(proposal, store)
        if proposal.status == "pushed":
            card = fixes.notice_card(f"✅ Approved and pushed: {proposal.title}", [
                {"title": "Branch", "value": f"[{proposal.branch}]({fixes.branch_url(proposal)})"},
                {"title": "Commit", "value": proposal.commit[:10]},
                {"title": "Merged", "value": "no - a person reviews and merges"}], "Good")
        else:
            card = fixes.notice_card(f"❌ Approved, but the push failed: {proposal.title}",
                                     [{"title": "Reason", "value": proposal.error}], "Attention")
    for send, thread in ((post, proposal.thread), (senior, "")):
        try:
            send(payload(card, thread))
        except Exception:  # noqa: BLE001
            log.exception("could not post the decision result")


@dataclass
class Job:
    question: str
    asker: str
    thread: str


JOBS: "queue.Queue[Job]" = queue.Queue(maxsize=MAX_QUEUE)


def handle(job: Job, sessions: Sessions, post: Callable[[dict], None] = post_to_teams) -> None:
    live = os.environ.get("TEAMS_THREAD_REPLIES", "0") == "1"
    every = float(os.environ.get("PROGRESS_EVERY", "8"))
    resume = sessions.get(job.thread)
    tracker = Tracker()
    started = time.monotonic()
    last_post = [started]

    def flush(force: bool = False) -> None:
        if not live or (not force and time.monotonic() - last_post[0] < every):
            return
        lines = tracker.take_progress()
        if lines:
            try:
                post(payload(progress_card(lines), job.thread))
            except Exception:  # noqa: BLE001 - progress is best effort
                log.exception("progress post failed")
            last_post[0] = time.monotonic()

    log.info("running (%s): %s", "follow-up" if resume else "new", job.question[:200])
    error = run_team(job.question, resume, tracker, flush)
    flush(force=True)
    took = time.monotonic() - started
    sessions.put(job.thread, tracker.session_id)

    failed = bool(error) or tracker.is_error or not tracker.result
    answer, fix = fixes.parse_fix(error or tracker.result or "(no answer came back)")
    if failed and not error:
        answer = "❌ The team could not finish this one.\n" + DETAILS_MARKER + "\n" + answer
    log.info("finished in %.0fs (error=%s, agents=%s)", took, failed, tracker.used_summary())
    try:
        post(payload(answer_card(job.question, answer, tracker, took, bool(resume), failed),
                     job.thread))
    except Exception:  # noqa: BLE001
        log.exception("could not post the answer to Teams")
    if fix and not failed:
        try:
            propose_fix(fix, job, post)
        except Exception:  # noqa: BLE001
            log.exception("fix proposal failed")


def worker(sessions: Sessions) -> None:
    while True:
        job = JOBS.get()
        try:
            handle(job, sessions)
        except Exception:  # noqa: BLE001 - keep the worker alive
            log.exception("job failed")
        JOBS.task_done()


# ======================================================== HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "atandra-teams-bridge"
    sessions: Sessions

    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    def _send(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, status: int, page: str) -> None:
        body = page.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Robots-Tag", "noindex")
        self.end_headers()
        self.wfile.write(body)

    def _is_approval(self) -> bool:
        return urllib.parse.urlsplit(self.path).path.rstrip("/").endswith("/approval")

    def do_GET(self):
        if not self._is_approval():
            return self._send(200, b'{"ok": true}')
        # GET only shows the confirm page: link scanners and previews must
        # never be able to approve anything.
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        pid, decision, token = query.get("id", ""), query.get("d", ""), query.get("t", "")
        ok = fixes.check_token(os.environ.get("APPROVAL_SECRET", ""), pid, decision, token)
        proposal = fix_store().get(pid) if ok else None
        self._html(200 if ok else 403, fixes.confirm_page(proposal, decision, token, ok))

    def _approval_post(self, body: bytes):
        form = dict(urllib.parse.parse_qsl(body.decode("utf-8", "replace")))
        pid, decision, token = form.get("id", ""), form.get("d", ""), form.get("t", "")
        if not fixes.check_token(os.environ.get("APPROVAL_SECRET", ""), pid, decision, token):
            log.warning("approval: bad token for %r", pid)
            return self._html(403, fixes.confirm_page(None, decision, token, False))
        proposal = fix_store().claim(pid, decision)
        if proposal is None:
            return self._html(200, fixes.confirm_page(fix_store().get(pid), decision, token, True))
        proposal.decided_note = form.get("note", "")[:300]
        fix_store().save(proposal)
        log.info("approval: %s %s (%s)", pid, decision, proposal.title)
        threading.Thread(target=finish_decision, args=(proposal,), daemon=True).start()
        done = ("Approved. Atandra is pushing the branch now; the result is posted in Teams."
                if decision == "approve" else "Rejected. Nothing will be pushed.")
        self._html(200, fixes._page("Thanks", f"<p>{fixes._esc(done)}</p>"))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._send(413)
        body = self.rfile.read(length)
        if self._is_approval():
            return self._approval_post(body)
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
                f"Sorry {name or 'there'}, Atandra only answers its owner. "
                f"(Your Teams id is {user_id or 'unknown'}.)"))

        question = question_from(activity.get("text", ""))
        if not question:
            # Some clients put the message only in an HTML attachment.
            for att in activity.get("attachments") or []:
                if isinstance(att, dict) and "html" in str(att.get("contentType", "")):
                    question = question_from(str(att.get("content") or ""))
                    if question:
                        break
        if not question:
            log.warning("empty question; raw text=%r attachments=%r",
                        str(activity.get("text", ""))[:500],
                        [a.get("contentType") for a in activity.get("attachments") or []
                         if isinstance(a, dict)])
            return self._send(200, reply("Ask me something after @Atandra, e.g. "
                                         "\"@Atandra is the system healthy right now?\""))
        thread = thread_root(activity)
        try:
            JOBS.put_nowait(Job(question, name or "you", thread))
        except queue.Full:
            return self._send(200, reply("I'm busy with several questions already - "
                                         "please ask again in a few minutes."))
        ahead = JOBS.qsize() - 1
        followup = self.sessions.get(thread) is not None
        text = ("🔁 Continuing this conversation" if followup else "🔎 Looking into it")
        if ahead > 0:
            text += f" ({ahead} question(s) ahead of yours)"
        live = os.environ.get("TEAMS_THREAD_REPLIES", "0") == "1"
        text += (" - I'll post what each agent is doing here." if live
                 else " - the answer will be posted in a minute or two.")
        self._send(200, reply(text))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for name in ("TEAMS_HMAC_SECRET", "TEAMS_POST_URL"):
        if not os.environ.get(name):
            raise SystemExit(f"teams-bridge: {name} is not set (see /etc/atandra/teams.env)")
    if not allowed_users(os.environ.get("TEAMS_ALLOWED_USERS", "")):
        log.warning("TEAMS_ALLOWED_USERS is empty: every sender is refused and told their id")
    sessions = Sessions(Path(os.environ.get("SESSIONS_FILE",
                                            str(Path.home() / ".atandra-teams/sessions.json"))))
    Handler.sessions = sessions
    host, _, port = os.environ.get("TEAMS_BIND", "127.0.0.1:3030").rpartition(":")
    threading.Thread(target=worker, args=(sessions,), daemon=True).start()
    log.info("listening on %s:%s (thread replies %s)", host, port,
             "on" if os.environ.get("TEAMS_THREAD_REPLIES") == "1" else "off")
    ThreadingHTTPServer((host, int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
