"""One owner for the ops folder's atomic file write (UNI-2667, 20/11/2026).

tick.py, sync_status.py and fleet_probe.py each carried their own copy of "temp file,
then os.replace". On Windows two writers renaming onto the same target at the same
moment get PermissionError (WinError 5): measured 176 of 200 trials with two threads and
no readers. POSIX rename has no such conflict. The fix is a short, bounded retry of the
rename on Windows only; the last writer wins, exactly as on POSIX.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

# Bounded: at most RETRIES extra tries, sleeping 5 ms, 10 ms, ... capped at 50 ms each
# (well under 2 s in total). Past that the PermissionError is real and is raised.
RETRIES = 40


def replace(source, target) -> None:
    """os.replace, retried briefly on Windows when another writer holds the target."""
    for attempt in range(RETRIES + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == RETRIES:
                raise
            time.sleep(min(0.005 * (attempt + 1), 0.05))


def read_text(path) -> str:
    """Path.read_text, retried briefly on Windows: opening a file at the instant another
    writer replaces it raises PermissionError there (measured 3 of 15 test runs). A real
    PermissionError still surfaces after the bounded retries, never a silent empty read."""
    path = Path(path)
    for attempt in range(RETRIES + 1):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if os.name != "nt" or attempt == RETRIES:
                raise
            time.sleep(min(0.005 * (attempt + 1), 0.05))
    raise AssertionError("unreachable")


def write_text(path, text: str) -> None:
    """Write via a uniquely named temp file beside the target, then replace().
    A failure leaves the old file whole and no temp file behind."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name + ".", delete=False) as out:
            tmp = Path(out.name)
            out.write(text)
        replace(tmp, path)
    except BaseException:
        try:
            if tmp is not None:
                tmp.unlink()
        except OSError:
            pass
        raise
