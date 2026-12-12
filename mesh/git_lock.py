"""Name the git lock that stopped a git command (RA-9095).

A leftover lock file stopped a fleet machine twice. RA-8885: four stale index.lock files
kept the Mini builder from settling its runs. RA-9095: a 0-byte index.lock in the MacBook
runner's own checkout failed its self-update, and the runner wrote STUCK for 17 days with a
reason that never named the lock. This module is the one rule both paths use: it reads the
lock path out of git's own failure text and says how old the file is.

It never removes a lock. A person, or the existing cleanup path, clears it once the reason
says which file it is.

clip() exists because the builder kept only the first 200 characters of git's stderr. On
the MacBook's long temp paths the cut fell inside "index.lock", so the stale_index_lock
alert never fired there (test_mesh_run_folder_alert failed on main for this reason).
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

# git: "fatal: Unable to create '<path>/index.lock': File exists." (any *.lock git takes)
_CREATE = re.compile(r"Unable to create '([^']+\.lock)'")


def named_in(text: str | None) -> str:
    """The lock path git's own message names, or ""."""
    found = _CREATE.search(text or "")
    return found.group(1) if found else ""


def describe(text: str | None, now: Callable[[], float] = time.time) -> str:
    """"git lock <path> exists, age <N>s", or "" when git's message names no lock."""
    path = named_in(text)
    if not path:
        return ""
    try:
        age = int(now() - Path(path).stat().st_mtime)
    except OSError:
        return f"git lock {path} (gone now)"
    return f"git lock {path} exists, age {age}s"


def clip(text: str | None, cap: int = 200) -> str:
    """git's stderr cut to `cap` characters, unless the cut would lose a lock path git
    named: then git's own lock line, whole, so named_in() still finds it."""
    text = (text or "").strip()
    path = named_in(text)
    if path and named_in(text[:cap]) != path:  # the cut must keep the whole quoted path
        return f"Unable to create '{path}': File exists."
    return text[:cap]
