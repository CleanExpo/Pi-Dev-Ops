"""tests/run_with_background_sleeper.py: run pytest while another thread sleeps.

RA-8670. `Python (pytest)` went red on main because a test replaced the shared
`time.sleep` with a fake that counted calls, and a thread left running by some
earlier test used up the count. Nothing in a single-test run has such a thread,
so the defect cannot be seen there. This driver supplies one: a daemon thread
that calls `time.sleep(0.002)` through the `time` module for the whole run,
exactly as a leaked worker would.

    .venv/bin/python tests/run_with_background_sleeper.py <pytest arguments>

Exit code: pytest's own, or 124 when the run has no result after
SLEEPER_LIMIT_SECONDS (default 120). A fake that another thread can exhaust
leaves the loop under test spinning for ever, so the limit is what turns that
hang into a failure. It is a wall-clock limit that only binds on failure: a
passing run takes a few seconds, and the default leaves a loaded machine room.

Not collected by pytest (the name does not start with `test_`).
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

LIMIT_EXIT = 124
DEFAULT_LIMIT_SECONDS = 120.0


def _sleep_for_ever() -> None:
    """Sleep through the `time` module, so a test's replacement is what gets called."""
    while True:
        try:
            time.sleep(0.002)
        except BaseException:  # noqa: BLE001 - a fake may raise in this thread; a leaked worker would die, this one keeps sleeping
            continue


def _stop_at_limit(limit: float, finished: threading.Event, err_fd: int) -> None:
    """End the process when `limit` seconds pass without a result.

    Waits on an Event, never on `time.sleep`: the test under the driver may have
    replaced it. Writes to a copy of the real stderr, because pytest redirects
    file descriptor 2 while it captures.
    """
    if finished.wait(limit):
        return
    os.write(err_fd, f"run_with_background_sleeper: no result after {limit:g}s, stopping\n".encode())
    os._exit(LIMIT_EXIT)


def main(argv: list[str]) -> int:
    import pytest

    here = Path(__file__).resolve().parent
    if sys.path and Path(sys.path[0] or ".").resolve() == here:
        del sys.path[0]  # the tree under test supplies its own tests/ directory, not this file's
    limit = float(os.environ.get("SLEEPER_LIMIT_SECONDS", DEFAULT_LIMIT_SECONDS))
    finished = threading.Event()
    threading.Thread(target=_stop_at_limit, args=(limit, finished, os.dup(2)), daemon=True).start()
    threading.Thread(target=_sleep_for_ever, daemon=True, name="background-sleeper").start()
    code = int(pytest.main(argv))
    finished.set()
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
