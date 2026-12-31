"""TestRunner - sandboxed execution of a reproducer, before and after a patch.

The sandbox is a throwaway COPY of the repo: the real project directory is
never patched, never written, never even cd-ed into. Tests run with a
stripped environment (PATH only - no credentials can leak into a generated
test), a hard timeout, and their exit code is the only thing believed.
"""

from __future__ import annotations

import ast
import re
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_S = 60
# A repo bigger than this is not copied; the run is skipped and SAID to be
# skipped - a silent skip would let an unexecuted reproducer look verified.
# A real multi-service repo's actual SOURCE routinely lands in the tens of
# megabytes once dependency trees, VCS metadata and embedded databases are
# excluded (see SKIP_DIR_NAMES/SKIP_DIR_SUFFIXES below) - incidental files
# that happen to sit in the repo (exported trace JSON, screenshots) can push
# a genuinely small codebase a few MB past a tighter limit for no reason
# related to whether the reproducer can run.
MAX_REPO_BYTES = 150 * 1024 * 1024

# Directory names never worth copying into a sandbox meant to run one Python
# (or similar) reproducer script - dependency trees, build output, VCS
# metadata, and embedded database storage. A real project's SurrealDB/
# RocksDB/LevelDB data directory is routinely gigabytes and irrelevant to
# whether a code fix makes a test pass; without this, a repo whose actual
# source is a few megabytes gets rejected outright by a size check that
# counted the database next to it. Both the size estimate below and the
# real copytree() call use this SAME list - previously they used different
# exclusions, so a repo that would have copied FINE (copytree already
# skipped .venv/node_modules) was rejected by a size check that did not.
SKIP_DIR_NAMES = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".codegraph",
    "dist", "build", ".tox", ".mypy_cache", ".pytest_cache",
}
# Directories identified by a suffix rather than an exact name - a database
# engine's own storage directory (SurrealDB, RocksDB and others commonly use
# a ".db" directory, not a single file) rather than a project convention.
SKIP_DIR_SUFFIXES = (".db",)


def _is_skippable_dir(path: Path) -> bool:
    return path.name in SKIP_DIR_NAMES or path.name.endswith(SKIP_DIR_SUFFIXES)
# How far from the diagnosed line a candidate match may sit and still be
# treated as "the one meant". Wide enough to survive a few lines of drift
# between when the incident was diagnosed and when the patch is written;
# narrow enough that two occurrences in DIFFERENT functions of a normal-
# sized file essentially never both fall inside it.
PROXIMITY_LINES = 15

_PATCHED_FILE = re.compile(r"^(?:---|\+\+\+)\s+(?:[ab]/)?(\S+)", re.M)


def _first_unparsable(work: Path, patch_text: str) -> tuple[str, str] | None:
    """The first patched Python file that no longer compiles, and why.

    Only files the patch touched, and only Python. A patch that corrupts a
    .py file is the tool's own bug and must never be reported as a test
    failure.
    """
    for name in _PATCHED_FILE.findall(patch_text or ""):
        if name == "/dev/null" or not name.endswith(".py"):
            continue
        target = work / name
        if not target.exists():
            continue
        try:
            ast.parse(target.read_text())
        except SyntaxError as exc:
            return name, f"{exc.__class__.__name__}: {exc.msg} (line {exc.lineno})"
        except (OSError, ValueError):
            continue
    return None




@dataclass
class RunResult:
    executed: bool
    exit_code: int
    output: str
    detail: str = ""


def repair_hunks(work: Path, patch_text: str) -> str:
    """Rewrite each hunk's @@ header from where its OLD side actually is.

    Model diffs get the hunk body right and the header wrong - no numbers at
    all ("@@"), or counts that do not add up - and patch(1) then refuses the
    whole thing as malformed. A hunk's old side (its context and removed
    lines, in order) is a block of the file; when that block occurs exactly
    once, the correct header follows from where it is, and the file's own
    text replaces the model's copy of those lines so whitespace cannot stop
    it. Returns "" when any hunk cannot be placed exactly once - nothing is
    guessed.
    """
    out: list[str] = []
    file_lines: list[str] = []
    hunk: list[str] = []

    def place() -> bool:
        if not hunk:
            return True
        old = [(i, line) for i, line in enumerate(hunk) if line[:1] in (" ", "-")]
        wanted = [line[1:].strip() for _, line in old]
        starts = [s for s in range(len(file_lines) - len(wanted) + 1)
                  if all(file_lines[s + k].strip() == wanted[k] for k in range(len(wanted)))]
        if len(wanted) == 0 or len(starts) != 1:
            return False
        start = starts[0]
        body, k = [], 0
        for line in hunk:
            if line[:1] in (" ", "-"):
                body.append(line[0] + file_lines[start + k])
                k += 1
            else:
                body.append(line)
        # Real context on both sides, as diff -u writes it: a hunk with no
        # leading context is taken by patch(1) as anchored at the top of the
        # file, and fails anywhere else.
        before = file_lines[max(0, start - 3):start]
        after = file_lines[start + len(wanted):start + len(wanted) + 3]
        body = [" " + line for line in before] + body + [" " + line for line in after]
        old_count = len(before) + len(wanted) + len(after)
        new_count = len(before) + sum(1 for line in hunk if line[:1] in (" ", "+")) + len(after)
        first = start - len(before) + 1
        out.append(f"@@ -{first},{old_count} +{first},{new_count} @@")
        out.extend(body)
        return True

    for raw in (patch_text or "").splitlines():
        if raw.startswith("--- "):
            if not place():
                return ""
            hunk = []
            out.append(raw)
        elif raw.startswith("+++ "):
            out.append(raw)
            name = raw[4:].strip()
            name = name[2:] if name.startswith("b/") else name
            try:
                file_lines = (work / name).read_text(errors="replace").splitlines()
            except OSError:
                return ""
        elif raw.startswith("@@"):
            if not place():
                return ""
            hunk = []
        elif raw[:1] in (" ", "-", "+") or raw == "":
            hunk.append(raw if raw else " ")
    if not place():
        return ""
    return "\n".join(out) + "\n"


def _by_hunk_line(candidates: list[int], hunk_line: int | None) -> list[int]:
    """A tie narrowed by the line the hunk header states, when exactly one
    candidate sits within a few lines of it. A model reads its line numbers
    off the numbered excerpts, so the header is usually right even when its
    counts are not: "except Exception:" occurs seven times in Paideia's
    main.py and the header said 589 for the one at 592. Only ever narrows a
    tie of exact text matches; the patched code must still compile and turn
    the reproducer from failing to passing."""
    if len(candidates) <= 1 or not hunk_line:
        return candidates
    near = [i for i in candidates if abs((i + 1) - hunk_line) <= HUNK_HEADER_SLACK]
    return near if len(near) == 1 else candidates


HUNK_HEADER_SLACK = 4


def _tolerant_apply(work: Path, patch_text: str, *,
                    near_line: int | None = None,
                    near_file: str = "") -> tuple[bool, str]:
    """Apply simple line-replacement hunks by unique prefix match.

    Handles the shapes model patches actually take: N removed lines with N
    added lines (1:1 replacement), or FEWER removed lines than added - a
    model routinely writes a one-line fix preceded by an explanatory
    comment, which is one "-" and several "+". Rejecting that outright, as
    a strict 1:1 checker does, means a correct one-line fix never even gets
    tested because it arrived with a comment attached.

    The safety property is unchanged either way: every removed line must
    still resolve to exactly ONE target line before anything is written.
    Extra added lines beyond the matched count are inserted immediately
    after the matched line, in order - never guessed at a second location.

    near_line/near_file: the 1-indexed line the DIAGNOSIS mapped to (not
    written by the model, so it cannot be gamed or mistyped by it). Real
    incidents keep landing on a removed line that is genuinely ambiguous by
    text alone - the same helper call copy-pasted into a sibling function -
    and four rounds of stricter prompt wording did not stop the model from
    writing the plain, ambiguous line anyway. Asking a human to disambiguate
    every time defeats the point of proposing a fix at all, so: when a
    removed line has multiple textual matches AND exactly one of them falls
    within PROXIMITY_LINES of the diagnosed line in the diagnosed file,
    THAT one is used. If two or more candidate matches are both near the
    hint, or there is no hint, this still refuses exactly as before - the
    hint only ever narrows a genuine tie to one, it never overrides an
    already-unique match and never picks among several equally-close ones.
    """
    current_file: Path | None = None
    minus: list[str] = []
    plus: list[str] = []

    hunk_line = None

    def flush() -> str | None:
        nonlocal minus, plus
        if current_file is None or not minus:
            minus, plus = [], []
            return None
        try:
            lines = current_file.read_text(errors="replace").splitlines(keepends=True)
        except OSError:
            return f"cannot read {current_file.name}"
        file_matches_hint = bool(
            near_line and near_file
            and current_file.name == Path(near_file).name)
        # A multi-line removal is almost always one contiguous block, and as a
        # BLOCK it is far more identifiable than its lines are separately: a
        # real hunk here removed a five-line raise whose closing ")" alone
        # matched 124 places in the file, so line-by-line matching refused a
        # patch whose block occurs exactly once. Try the block first; fall
        # back to per-line matching when it is not contiguous.
        targets: list[int] = []
        stripped = [m.strip() for m in minus]
        if len(minus) > 1:
            starts = [
                i for i in range(len(lines) - len(minus) + 1)
                if all(lines[i + off].strip() == stripped[off]
                       for off in range(len(minus)))
            ]
            if len(starts) != 1 and file_matches_hint:
                near = [i for i in starts
                        if abs((i + 1) - near_line) <= PROXIMITY_LINES]
                if len(near) == 1:
                    starts = near
            starts = _by_hunk_line(starts, hunk_line)
            if len(starts) == 1:
                targets = list(range(starts[0], starts[0] + len(minus)))

        for old_line in (minus if not targets else []):
            wanted = old_line.strip()
            hits = [i for i, line in enumerate(lines)
                    if line.strip().startswith(wanted) or wanted in line]
            if len(hits) != 1 and file_matches_hint:
                near = [i for i in hits
                        if abs((i + 1) - near_line) <= PROXIMITY_LINES]
                if len(near) == 1:
                    hits = near
            hits = _by_hunk_line(hits, hunk_line)
            if len(hits) != 1:
                return f"{len(hits)} matches for {wanted[:40]!r} - not unique"
            targets.append(hits[0])
        # Pair each removed line with its replacement 1:1; any extra "+"
        # lines beyond that are new lines inserted after the last match, and
        # any removed line left over is a DELETION - the shape of a fix that
        # takes a wrong guard out. Rejecting those outright meant the patch
        # was never applied at all, and the run then reported "the patch did
        # not make the reproducer pass" - true, but only because the
        # reproducer had been re-run against untouched code.
        replacements = list(zip(targets, plus[:len(minus)]))
        extra = plus[len(minus):]
        deletions = targets[len(plus):]
        # Reusing the TARGET's indentation is right for a one-line fix, where
        # the model often writes the line with no leading whitespace at all.
        # It is wrong for a multi-line block: each replacement line would
        # inherit the indent of whatever line it happened to land on, which
        # for a block spanning several nesting levels produces text that is
        # not valid Python - the reproducer then dies on a syntax error
        # (exit 2) and the run reports the patch as not fixing anything. When
        # the patch carries its own indentation, that indentation IS the fix.
        block_replace = len(replacements) > 1
        for index, new_line in replacements:
            if block_replace and new_line[:1] in (" ", "\t"):
                lines[index] = new_line.rstrip("\n") + "\n"
            else:
                indent = lines[index][: len(lines[index]) - len(lines[index].lstrip())]
                lines[index] = indent + new_line.strip() + "\n"
        if extra and replacements:
            last_index = replacements[-1][0]
            indent = lines[last_index][: len(lines[last_index]) - len(lines[last_index].lstrip())]
            insert_at = last_index + 1
            for offset, new_line in enumerate(extra):
                # Reusing the ANCHOR's indentation is right when the model
                # wrote the line flush left, and wrong whenever the patch
                # carries its own. Inserting a guard after `async def chat(...)`
                # anchored on a line at column 0 put the whole block at column
                # 0 too, inside a body that needs four spaces - IndentationError
                # before the reproducer could run, blamed on the patch.
                if new_line[:1] in (" ", "\t"):
                    lines.insert(insert_at + offset, new_line.rstrip("\n") + "\n")
                else:
                    lines.insert(insert_at + offset, indent + new_line.strip() + "\n")
        # Highest index first, so earlier deletions do not shift later ones.
        for index in sorted(deletions, reverse=True):
            del lines[index]
        current_file.write_text("".join(lines))
        minus, plus = [], []
        return None

    for raw in (patch_text or "").splitlines():
        if raw.startswith("+++ "):
            error = flush()
            if error:
                return False, error
            name = raw[4:].strip()
            name = name[2:] if name.startswith("b/") else name
            current_file = work / name
        elif raw.startswith("-") and not raw.startswith("---"):
            minus.append(raw[1:])
        elif raw.startswith("+") and not raw.startswith("+++"):
            plus.append(raw[1:])
        elif raw.startswith("@@"):
            error = flush()
            if error:
                return False, error
            stated = re.match(r"@@ -(\d+)", raw)
            hunk_line = int(stated.group(1)) if stated else None
    error = flush()
    if error:
        return False, error
    return True, "applied tolerantly"


_VENV_NAMES = (".venv", "venv", "env", ".virtualenv")
# Interpreters chosen by the operator per repository (resolved repo path ->
# python). A git clone carries no virtualenv - they are never committed - so
# the search below finds nothing in it and falls back to a bare python3 that
# cannot import the project. Set from the dashboard's repository settings.
INTERPRETERS: dict[str, str] = {}
# Directories the last venv search walked, nearest-first.
_SEARCH: list = []


# Code a model wrote runs with NO network. Without this a reproducer reached a
# real Redis on the operator's machine (127.0.0.1:6379) through the project's
# graph client and sent it commands. Reproducers stand in for every outside
# call anyway, so a blocked connection is the correct outcome: it fails loudly
# ("Operation not permitted") instead of touching a database.
#
# Nor does it get the operator's files. It may write only where it was told
# to (the sandbox copy, temp folders), and it cannot read the folders where
# credentials live, even though it runs as the operator's own user.
_SECRET_PATHS = (
    ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", ".netrc",
    ".git-credentials", ".npmrc", ".pypirc", ".config/gh", ".config/gcloud",
    ".config/anthropic", ".claude", ".atandra", ".aegis", "Library/Keychains",
)


def _secret_paths() -> list[Path]:
    home = Path.home()
    found = []
    for name in _SECRET_PATHS:
        path = home / name
        if path.exists():
            found.append(path)
            if path.is_symlink():      # ~/.atandra may link to ~/.aegis
                found.append(path.resolve())
    return list(dict.fromkeys(found))


def _temp_dirs() -> list[Path]:
    return list(dict.fromkeys(Path(p).resolve() for p in (tempfile.gettempdir(), "/tmp")
                              if Path(p).is_dir()))


def _sbpl(path: Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _macos_profile(writable: list[Path]) -> str:
    allowed = " ".join(f"(subpath {_sbpl(p)})" for p in [*writable, *_temp_dirs()])
    hidden = " ".join(f"(subpath {_sbpl(p)})" for p in _secret_paths())
    return ("(version 1)(allow default)"
            "(deny network-outbound (remote ip))"
            "(deny network-inbound (local ip))"
            "(deny network-bind (local ip))"
            # The last matching rule wins: no writes, then the few places allowed.
            '(deny file-write* (subpath "/"))'
            f'(allow file-write* {allowed} (literal "/dev/null") (literal "/dev/zero")'
            ' (regex #"^/dev/(tty|fd/|stdout|stderr|dtracehelper)"))'
            + (f"(deny file-read* {hidden})" if hidden else ""))


_BWRAP: list[str] | None = None
_BWRAP_BASE = ["--ro-bind", "/", "/", "--dev", "/dev", "--unshare-net",
               "--die-with-parent", "--new-session"]


def _bwrap_options() -> list[str]:
    """The bubblewrap options that work here, or [] when it cannot run at all.

    A fresh /proc needs a process namespace, which a Docker container usually
    refuses; there the host's /proc is shared read-only instead. Each choice is
    tried with exactly the options the real run will use."""
    global _BWRAP
    if _BWRAP is None:
        _BWRAP = []
        if shutil.which("bwrap"):
            for extra in (["--unshare-pid", "--proc", "/proc"], ["--ro-bind", "/proc", "/proc"]):
                options = [*_BWRAP_BASE, *extra]
                if subprocess.run(["bwrap", *options, "true"], capture_output=True).returncode == 0:
                    _BWRAP = options
                    break
    return _BWRAP


def _bwrap_works() -> bool:
    return bool(_bwrap_options())


def _bwrap(command: list[str], writable: list[Path]) -> list[str]:
    wrapped = ["bwrap", *_bwrap_options()]
    for path in _temp_dirs():
        wrapped += ["--tmpfs", str(path)]
    for path in _secret_paths():
        wrapped += ["--tmpfs", str(path)] if path.is_dir() else ["--ro-bind", "/dev/null", str(path)]
    for path in writable:      # after the tmpfs mounts, so a sandbox under /tmp stays visible
        wrapped += ["--bind", str(path), str(path)]
    return [*wrapped, *command]


def isolated(command: list[str], writable: list[Path] | tuple = ()) -> tuple[list[str], str]:
    """`command` wrapped in a sandbox, and how ("" when it could not be).

    `writable` are the only folders (besides temp) it may change. How:
      sandbox-exec / bwrap  no network, writes confined, credential folders hidden
      unshare               no network only: neither of the others is available

    ATANDRA_SANDBOX_NETWORK=allow turns this off, for a project whose tests are
    known to need a local service.
    """
    import sys as _sys
    if os.environ.get("ATANDRA_SANDBOX_NETWORK", "").lower() == "allow":
        return command, ""
    writable = [Path(p).resolve() for p in writable]
    if _sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return ["sandbox-exec", "-p", _macos_profile(writable), *command], "sandbox-exec"
    if _sys.platform.startswith("linux"):
        if _bwrap_works():
            return _bwrap(command, writable), "bwrap"
        if shutil.which("unshare"):
            probe = subprocess.run(["unshare", "-rn", "true"], capture_output=True)
            if probe.returncode == 0:
                return ["unshare", "-rn", *command], "unshare"
    return command, ""


def _copy_ignore(directory: str, names: list[str]) -> set[str]:
    """What the sandbox copy leaves out: build and cache folders, things that
    cannot be copied, and the project's real settings. Code a model wrote gets
    placeholders (placeholder_settings), never the operator's .env."""
    skipped = set(shutil.ignore_patterns(
        *SKIP_DIR_NAMES, *("*" + suffix for suffix in SKIP_DIR_SUFFIXES),
        "*.sock", "*.pid", ".DS_Store")(directory, names))
    return skipped | {name for name in names
                      if (name == ".env" or name.startswith(".env."))
                      and name not in {".env.example", ".env.sample", ".env.template"}}


_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
PLACEHOLDER = "atandra-sandbox-placeholder"
# How code says a setting is missing: "X is not set", os.environ["X"], pydantic.
# One name or a list ("FRAPPE_API_KEY / FRAPPE_API_SECRET are not set").
_SETTING_NAME = r"[A-Z][A-Z0-9_]{2,}"
_MISSING_SETTING = re.compile(
    rf"((?:{_SETTING_NAME}(?:\s*[/,&]\s*|\s+(?:and|or)\s+)?)+)\s+"
    r"(?:is|are) (?:not set|required|missing|not configured)|must be set"
    rf"|KeyError: '({_SETTING_NAME})'"
    rf"|(?:environment variable|env var)[^A-Z]{{0,20}}({_SETTING_NAME})")


def placeholder_settings(repo: Path, hint: str = "",
                         only: set[str] | None = None) -> dict[str, str]:
    """The settings a project's code expects, with placeholder values.

    `only` limits them to the names the code has actually demanded: filling
    every setting also filled telemetry keys (OPIK_API_KEY), and the project
    then tried to send traces from the sandbox. A setting is only given a
    placeholder once the code refuses to run without it.

    A project often refuses to import without its configuration -
    Paideia's config.py raises "AGENT_PLATFORM_SECRET is not set" - and a
    sandbox, by design, carries none of the operator's environment. The
    project's own .env.example names every setting; filling the empty ones
    with a placeholder lets the code load while no real secret ever reaches
    code a model wrote. The real .env is never read. Values the example
    states itself (a localhost URL, a flag) are kept: they are already
    committed to the repository.
    """
    folders = []
    if hint:
        here = (repo / hint).parent
        while str(here).startswith(str(repo)) and here != here.parent:
            folders.append(here)
            if here == repo:
                break
            here = here.parent
    folders.append(repo)
    settings: dict[str, str] = {}
    for folder in reversed(dict.fromkeys(folders)):      # root first, nearest wins
        example = folder / ".env.example"
        try:
            lines = example.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = _ENV_LINE.match(line)
            if not match or line.lstrip().startswith("#"):
                continue
            value = match.group(2).split(" #")[0].strip().strip("'\"")
            settings[match.group(1)] = value or PLACEHOLDER
    if only is not None:
        return {name: settings.get(name, PLACEHOLDER) for name in only}
    return settings


def missing_settings(output: str) -> list[str]:
    """The settings a failed run said it needs (possibly several), or []."""
    found = _MISSING_SETTING.search(output or "")
    if not found:
        return []
    text = next((g for g in found.groups() if g), "")
    return re.findall(_SETTING_NAME, text)


def _interpreter_for(repo: Path, hint: str = "") -> str:
    """The python that can actually import this project.

    A reproducer runs against the project's own code, so it needs the
    project's own dependencies. A bare "python3" has none of them, and the
    import error that follows looks exactly like a badly written
    reproducer - it is not, it is the wrong interpreter.

    A monorepo keeps its venv beside the SERVICE, not at the root:
    paideia's chatbot has services/chatbot/venv with fastapi in it while
    the root has nothing. Looking only at the top level told the user to
    create a virtualenv they already had. The hint is the file the
    evidence mapped to, so the search starts where the code being fixed
    actually lives and walks up from there.
    """
    chosen = INTERPRETERS.get(str(Path(repo).resolve()))
    if chosen and Path(chosen).is_file():
        return chosen
    starts = []
    if hint:
        here = (repo / hint).parent if not hint.startswith("/") else Path(hint).parent
        while here != here.parent and str(here).startswith(str(repo)):
            starts.append(here)
            here = here.parent
    starts.append(repo)
    _SEARCH.clear()
    _SEARCH.extend(starts)
    for base in starts:
        for name in _VENV_NAMES:
            for exe in ("python", "python3"):
                path = base / name / "bin" / exe
                if path.is_file():
                    return str(path)
    # Nothing beside the code: try any service venv in the repo, nearest
    # first, rather than giving up on a dependency that is installed.
    for cfg in sorted(repo.glob("*/*/*/pyvenv.cfg")) + sorted(repo.glob("*/*/pyvenv.cfg")):
        for exe in ("python", "python3"):
            path = cfg.parent / "bin" / exe
            if path.is_file():
                return str(path)
    return "python3"


def _import_root(work: Path, hint: str) -> Path:
    """Where this code expects to be imported from.

    The nearest ancestor of the mapped file that looks like a project root
    of its own - a pytest.ini, a pyproject.toml, or a venv beside it. For a
    single-package repo that is the repo; for a monorepo service it is the
    service directory, which is the whole difference between
    "ModuleNotFoundError: agents" and a reproducer that runs.
    """
    if not hint:
        return work
    here = (work / hint).parent
    while here != work.parent and str(here).startswith(str(work)):
        markers = ("pytest.ini", "pyproject.toml", "setup.py", "tox.ini")
        if any((here / m).is_file() for m in markers):
            return here
        if any((here / v / "bin").is_dir() for v in _VENV_NAMES):
            return here
        here = here.parent
    return work


def _dotted_module(repo: Path, hint: str) -> str:
    """The import statement the mapped file actually needs.

    A monorepo service is its own import root, so the same file is
    `services.chatbot.api` from the repo and `api` from the service. One
    formula, used both to tell the model how to spell its imports and to
    smoke-test that the import resolves before spending a call writing a
    reproducer against it.
    """
    if not hint:
        return ""
    root = _import_root(repo, hint)
    try:
        inside = str((repo / hint).relative_to(root))
    except (ValueError, OSError):
        inside = hint
    return inside[:-3].replace("/", ".") if inside.endswith(".py") else ""


class TestRunner:
    def __init__(self, repo_path: str | Path, hint: str = "",
                hint_line: int | None = None) -> None:
        self.repo = Path(repo_path).resolve()
        # Where the code under test lives, so the venv search starts there.
        self.hint = hint
        # The 1-indexed line the DIAGNOSIS mapped to in that file - from
        # facts, never from the patch the model writes. Lets the applier
        # break a textual tie the model itself cannot reliably avoid
        # creating (see PROXIMITY_LINES).
        self.hint_line = hint_line
        # Settings the project's code demanded, given placeholders; learnt by
        # smoke_test so later runs - reproducer, patched code - load too.
        self.settings: set[str] = set()
        # How the last run was cut off from the network ("" = it was not).
        self.network_isolation = ""

    def _repo_size(self) -> int:
        # os.walk (not Path.rglob) because dirnames can be pruned IN PLACE -
        # rglob still descends into a skipped 3GB database directory just to
        # discard each file one at a time, which alone took several seconds
        # against a real project's SurrealDB storage.
        total = 0
        for dirpath, dirnames, filenames in os.walk(self.repo):
            dirnames[:] = [d for d in dirnames if not _is_skippable_dir(Path(d))]
            for name in filenames:
                try:
                    total += (Path(dirpath) / name).stat().st_size
                except OSError:
                    continue
                if total > MAX_REPO_BYTES:
                    return total
        return total

    def smoke_test(self) -> RunResult:
        """Can the discovered interpreter even import the target code?

        SWE-smith and Repo2Run both run this before spending a model call on
        a reproducer: a stale venv, a missing dependency, or a wrong import
        root produces the exact same ModuleNotFoundError as a badly written
        reproducer, and paying for an LLM call to discover that is a waste
        found too late. This finds it in under a second, in the same
        sandbox copy the real run will use, so a broken environment is
        caught here rather than blamed on the model afterwards.
        """
        module = _dotted_module(self.repo, self.hint)
        probe = (f"import {module}\nprint('ok')\n" if module
                 else "print('ok')\n")
        result = self.run("atandra_smoke.py", probe)
        # A project that will not import without a setting says which one;
        # give exactly that one a placeholder and try again.
        for _ in range(12):
            if not result.executed or result.exit_code == 0:
                break
            names = set(missing_settings(result.output)) - self.settings
            if not names:
                break
            self.settings |= names
            result = self.run("atandra_smoke.py", probe)
        return result

    def run(self, test_filename: str, test_content: str,
            patch_text: str = "") -> RunResult:
        if self._repo_size() > MAX_REPO_BYTES:
            return RunResult(False, -1, "", "repo exceeds sandbox copy limit - "
                                           "run the reproducer yourself")
        sandbox = Path(tempfile.mkdtemp(prefix="atandra-sandbox-"))
        try:
            work = sandbox / "repo"
            # Sockets, fifos and device files cannot be copied - copytree
            # raises on the first one and the whole proposal dies with an
            # errno nobody can act on. CodeGraph leaves a daemon.sock in the
            # repo it indexes, so this is the common case, not an edge one.
            shutil.copytree(self.repo, work, ignore=_copy_ignore,
                            ignore_dangling_symlinks=True)
            if patch_text:
                patch_bin = shutil.which("patch")
                if patch_bin is None:
                    applied, detail = _tolerant_apply(
                        work, patch_text,
                        near_line=self.hint_line, near_file=self.hint)
                    if not applied:
                        return RunResult(False, -1, "",
                                         f"no patch tool and {detail}")
                    patch_text = ""  # applied; skip the subprocess path
            if patch_text:
                patched = subprocess.run(
                    ["/usr/bin/patch", "-p1", "--forward", "--silent"],
                    input=patch_text, text=True, cwd=work,
                    capture_output=True, timeout=TIMEOUT_S)
                if patched.returncode != 0:
                    # Right body, wrong header: rebuild the headers from where
                    # each hunk's old side really is and let patch(1) try again.
                    repaired = repair_hunks(work, patch_text)
                    if repaired:
                        patched = subprocess.run(
                            ["/usr/bin/patch", "-p1", "--forward", "--silent"],
                            input=repaired, text=True, cwd=work,
                            capture_output=True, timeout=TIMEOUT_S)
                if patched.returncode != 0:
                    # Model diffs are notoriously loose with context: the
                    # first live run's hunk omitted a trailing comment on the
                    # '-' line and patch(1) rightly refused it. For simple
                    # line replacements, match tolerantly - and fail honestly
                    # when the match is not unique.
                    applied, detail = _tolerant_apply(
                        work, patch_text,
                        near_line=self.hint_line, near_file=self.hint)
                    if not applied:
                        return RunResult(False, patched.returncode,
                                         patched.stdout + patched.stderr,
                                         f"patch did not apply ({detail})")
            # Does every file the patch touched still PARSE? patch(1) is happy
            # to leave a file that no longer compiles - one real patch removed
            # the only statement under a `try:` and re-added it nested a level
            # deeper, leaving the try with no body. Without this check the
            # breakage surfaced as the reproducer crashing, reported as
            # "possibly the patch removed something the reproducer still
            # needs" - which sends the reader to inspect a test that was fine.
            if patch_text:
                broken = _first_unparsable(work, patch_text)
                if broken:
                    return RunResult(
                        False, 1, broken[1],
                        f"the patch left {broken[0]} unparsable: {broken[1]}")
            # A monorepo service is usually its own import root: paideia's
            # chatbot holds agents/ and config/ beside api.py and a
            # pytest.ini of its own, so `from agents.orchestrator import x`
            # only resolves with services/chatbot on the path, never from
            # the repo root. Run the reproducer where its imports resolve.
            root = _import_root(work, self.hint)
            test_path = root / test_filename
            test_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.write_text(test_content)
            # The interpreter is the real project's venv - the sandbox is a
            # copy, so that venv's sys.path still points at the ORIGINAL
            # tree. Without PYTHONPATH the reproducer either imports the
            # unpatched code (proving nothing) or fails to find it at all.
            # Pointing it at the copy is what makes before/after mean
            # anything.
            command, how = isolated([_interpreter_for(self.repo, self.hint), test_filename],
                                    writable=[sandbox])
            self.network_isolation = how
            completed = subprocess.run(
                command,
                cwd=root, text=True,
                capture_output=True, timeout=TIMEOUT_S,
                env={**placeholder_settings(self.repo, self.hint, self.settings),
                     "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                     # ONLY the import root. Adding the repo root as well
                     # looks harmless and is not: paideia has a top-level
                     # agents/ that shadows services/chatbot/agents/, so
                     # the reproducer resolved the wrong package and died
                     # on ModuleNotFoundError - with the right files sitting
                     # in the copy. Python already puts the script's own
                     # directory first; one path is the whole requirement.
                     "PYTHONPATH": str(root),
                     "PYTHONDONTWRITEBYTECODE": "1"},
            )
            return RunResult(True, completed.returncode,
                             (completed.stdout + completed.stderr)[-2000:])
        except subprocess.TimeoutExpired:
            return RunResult(True, -1, "", f"timed out after {TIMEOUT_S}s")
        finally:
            shutil.rmtree(sandbox, ignore_errors=True)
