"""tests/test_mesh_sleep_fake_isolation.py: a sleep fake belongs to one thread.

RA-8670. The mesh runner suites end `main()`'s loop by replacing `time.sleep`
with a fake that raises `Break`. `runner.time` is the standard `time` module,
so that fake is the sleep for every thread in the process. On 28/11/2026 a
thread left behind by an earlier test called it, used up the count, and the
hold-reporting test failed on main with `assert 2 == 4`.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mesh_helpers  # noqa: E402
from mesh_helpers import Break, install_sleep_fake  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DRIVER = REPO_ROOT / "tests" / "run_with_background_sleeper.py"
HOLD_TEST = ("tests/test_mesh_runner_hold_reporting.py::"
             "test_every_hold_line_is_timestamped_with_its_reason_and_a_long_hold_alerts")
DRIVER_LIMIT_S = 60    # the driver exits 124 here; a passing run takes a few seconds
PARENT_LIMIT_S = 120   # second layer: this process ends the driver if its own limit fails


def test_hold_reporting_passes_while_another_thread_sleeps():
    """The run that turned main red, reproduced: the same test, with one more
    thread calling `time.sleep` for its whole length. Both limits only bind on
    failure, where the alternative is a suite that never finishes."""
    proc = subprocess.run(
        [sys.executable, str(DRIVER), HOLD_TEST, "-q", "-p", "no:cacheprovider"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=PARENT_LIMIT_S,
        env={**os.environ, "SLEEPER_LIMIT_SECONDS": str(DRIVER_LIMIT_S)},
    )
    assert proc.returncode == 0, (
        f"exit {proc.returncode} (124 = no result within {DRIVER_LIMIT_S}s)\n"
        f"{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")


# ── the helper itself ────────────────────────────────────────────────────────
# These run on a stand-in clock, so they never replace the shared `time.sleep`
# and cannot be disturbed by, or disturb, any other thread in the suite.

OTHER_THREAD_SLEEPS = 5


def _stub_module():
    """Something shaped like a module under test: it has `.time.sleep`."""
    return SimpleNamespace(time=SimpleNamespace(sleep=None))


def _handwritten_fake(mod, stop_at: int) -> list:
    """The pattern RA-8670 removes, kept here as the negative control: it counts
    every caller and raises for whichever thread makes call number `stop_at`."""
    calls: list = []

    def sleep(secs):
        calls.append(secs)
        if len(calls) == stop_at:
            raise Break()

    mod.time = SimpleNamespace(sleep=sleep)
    return calls


def _owner_call_that_breaks(mod, limit: int = 12) -> int | None:
    """Another thread sleeps first, to completion; then count the owner's sleeps
    until one raises `Break`. None means the owner's loop would never have ended."""
    def other_thread():
        for _ in range(OTHER_THREAD_SLEEPS):
            try:
                mod.time.sleep(0.25)
            except Break:
                continue

    worker = threading.Thread(target=other_thread)
    worker.start()
    worker.join(30)
    assert not worker.is_alive()
    for number in range(1, limit + 1):
        try:
            mod.time.sleep(1)
        except Break:
            return number
    return None


@pytest.fixture
def passed_through(monkeypatch) -> list:
    """Stand in for the real sleep, so a passed-through call is seen, not waited for."""
    seen: list = []
    monkeypatch.setattr(mesh_helpers, "_REAL_SLEEP", seen.append)
    return seen


def test_the_handwritten_pattern_lets_another_thread_use_up_the_count():
    mod = _stub_module()
    calls = _handwritten_fake(mod, stop_at=4)
    assert _owner_call_that_breaks(mod) is None, "the owner's loop never ends: this is the hang"
    assert calls[:OTHER_THREAD_SLEEPS] == [0.25] * OTHER_THREAD_SLEEPS, "the other thread was counted"


def test_the_helper_counts_and_raises_for_its_own_thread_only(monkeypatch, passed_through):
    mod = _stub_module()
    calls = install_sleep_fake(monkeypatch, mod, lambda calls: len(calls) == 4)
    assert _owner_call_that_breaks(mod) == 4
    assert calls == [1, 1, 1, 1], "only the owner's sleeps are recorded"
    assert passed_through == [0.25] * OTHER_THREAD_SLEEPS, "every other call reached the real sleep"


def test_each_runs_for_the_owner_before_the_stop_is_decided(monkeypatch, passed_through):
    mod, order = _stub_module(), []
    install_sleep_fake(monkeypatch, mod, lambda calls: order.append("stop?") or len(calls) == 2,
                       each=lambda secs: order.append(secs))
    assert _owner_call_that_breaks(mod) == 2
    assert order == [1, "stop?", 1, "stop?"]
    assert len(passed_through) == OTHER_THREAD_SLEEPS, "`each` never ran for the other thread"


def test_without_a_stop_rule_the_helper_only_records(monkeypatch, passed_through):
    mod = _stub_module()
    calls = install_sleep_fake(monkeypatch, mod)
    assert _owner_call_that_breaks(mod, limit=3) is None
    assert calls == [1, 1, 1] and len(passed_through) == OTHER_THREAD_SLEEPS


def test_on_the_real_time_module_another_thread_really_sleeps(monkeypatch):
    """The stand-in clock proves the rule; this proves it on the module the
    runner suites patch. `time.sleep` never returns early, so the lower bound
    on the other thread's elapsed time cannot flake under load."""
    calls = install_sleep_fake(monkeypatch, SimpleNamespace(time=time), lambda calls: len(calls) == 2)
    elapsed: list[float] = []

    def other_thread():
        started = time.monotonic()
        time.sleep(0.05)
        elapsed.append(time.monotonic() - started)

    worker = threading.Thread(target=other_thread)
    worker.start()
    worker.join(30)
    assert elapsed and elapsed[0] >= 0.05 and calls == []
    time.sleep(30)          # the owner: recorded, not slept
    with pytest.raises(Break):
        time.sleep(30)
    assert calls == [30, 30]
    monkeypatch.undo()
    assert time.sleep is mesh_helpers._REAL_SLEEP
