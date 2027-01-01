"""Writing a file so that a crash leaves either the old version or the new one.

Path.write_text truncates the file first, then writes. A process killed in
between, or a full disk, leaves an empty or half-written file, and a JSON
file that no longer parses reads back as "no data": saved repositories,
watched sources or fix settings quietly vanish. Here the new contents go to a
temporary file beside the target and replace it in one step.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path


def write_text_atomic(path: Path | str, text: str, encoding: str = "utf-8") -> None:
    """Write `text` to `path` in one step: readers see the old file or the new.

    The file keeps the permissions it already had; a new one gets the usual
    defaults, as Path.write_text would give it. Errors are OSError, as with
    write_text, and leave the original untouched.
    """
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        mode = path.stat().st_mode & 0o7777
    except OSError:
        mode = None
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, "w", encoding=encoding) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
