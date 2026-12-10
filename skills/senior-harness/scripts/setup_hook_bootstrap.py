#!/usr/bin/env python3
"""Watchdog for lifecycle-hook interpreter and import failures.

A driver that cannot run at all (missing import, crash, timeout) fails closed on
PreToolUse, so a broken harness never lets an edit, push or deploy through. On the
prompt-level events (UserPromptSubmit, SessionStart) it warns and exits 1, which
Claude Code treats as a non-blocking error: the prompt goes through, the warning is
shown, and tool use is still guarded (RA-9085). A deliberate non-zero exit from a
working driver blocks on every event.
"""
from __future__ import annotations

import runpy
import signal
import sys


TIMEOUT_SECONDS = 30
ADVISORY_EVENTS = frozenset({"UserPromptSubmit", "SessionStart"})
REPAIR_HINT = (
    "Repair: run skills/senior-harness/scripts/install_senior_harness.sh "
    "from the Pi-Dev-Ops checkout."
)


def _timeout(_signum: int, _frame: object) -> None:
    raise TimeoutError("Senior Harness hook exceeded its runtime limit")


def _event(arguments: list[str]) -> str:
    """The value after --event, or an empty string."""
    for index, argument in enumerate(arguments[:-1]):
        if argument == "--event":
            return arguments[index + 1]
    return ""


def _report_failure(exc: BaseException, event: str) -> int:
    """Print why the driver could not run and choose the exit code for the event."""
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    if event in ADVISORY_EVENTS:
        print(
            f"Senior Harness hook could not run ({detail}). Prompt allowed; "
            f"tool use stays blocked until this is fixed. {REPAIR_HINT}",
            file=sys.stderr,
        )
        return 1
    print(f"Senior Harness hook failed closed ({detail}). {REPAIR_HINT}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    arguments = list(argv or sys.argv[1:])
    if not arguments:
        print("Senior Harness hook bootstrap has no driver path", file=sys.stderr)
        return 2
    driver, *driver_arguments = arguments
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(TIMEOUT_SECONDS)
    sys.argv = [driver, *driver_arguments]
    try:
        runpy.run_path(driver, run_name="__main__")
    except SystemExit as exc:
        status = exc.code if isinstance(exc.code, int) else 1
        if status == 0:
            return 0
        print("Senior Harness hook driver failed closed", file=sys.stderr)
        return 2
    except BaseException as exc:
        return _report_failure(exc, _event(driver_arguments))
    finally:
        signal.alarm(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
