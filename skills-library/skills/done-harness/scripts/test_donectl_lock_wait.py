"""Controls for UNI-3542: a criterion's time limit starts when its shared lock is held.

Before UNI-3542 recipes were written `/usr/bin/lockf <shared lock> cmd`, so the criterion
timer wrapped lockf, time queued behind other jobs counted against the check, and correct
code read FAILED, exit 124 (RA-8109, RA-8608). A criterion now names its lock in a
`"lock"` field; verify takes it first-come-first-served through heavy_lock.py, starts the
timer once it is held, and runs the recipe exactly as written. Each test builds a real
throwaway repository and contract through donectl and holds the lock from a real separate
/usr/bin/lockf process. Plain Python, as scripts/run-estate-checks.py runs it:
    python3 skills/done-harness/scripts/test_donectl_lock_wait.py      (exit 1 on any failure)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import donectl  # noqa: E402
from test_donectl_verify import crit, locked, make_repo  # noqa: E402
import heavy_lock  # noqa: E402
from test_heavy_lock import SPAWNED, bare_holder  # noqa: E402

LOCKF = "/usr/bin/lockf"


def lock_file(tmp):
    d = os.path.join(tmp, "hot tmp")  # the real lock path has spaces in it
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "ra-heavy.lock")


def hold(lock, tmp):
    """A real /usr/bin/lockf holding `lock` until release() is called. Returns once it holds."""
    gate = os.path.join(tmp, "release.gate")
    p = bare_holder(lock, gate)

    def release():
        open(gate, "w").close()
        p.wait(timeout=30)
    return release


def release_after_queued(lock, release, seconds):
    """In the background: once a waiter is in the queue, keep holding `seconds` more, then release."""
    def run():
        end = time.monotonic() + 60
        while not heavy_lock.status(lock)["waiters"] and time.monotonic() < end:
            time.sleep(0.05)
        time.sleep(seconds)
        release()
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th


def wait_env(seconds):
    os.environ[donectl.LOCK_WAIT_ENV] = str(seconds)


def test_a_lock_held_past_the_time_limit_is_not_a_code_failure(tmp):
    lock = lock_file(tmp)
    flag = os.path.join(os.environ["HOME"], "ran.flag")
    locked([crit("C1", "/usr/bin/touch '%s'" % flag, timeout=10, lock=lock)])
    release = hold(lock, tmp)
    th = release_after_queued(lock, release, 12)  # queued 12 s; the criterion may run 10 s
    try:
        out, rc = donectl.verify()
    finally:
        th.join(timeout=70)
        release()
    m = out["matrix"][0]
    assert not (m.get("exit_code") == 124 and m["evidence"] == "FAILED"), (
        "queue time was counted against the check: %s" % m)
    assert m["evidence"] == "PROVEN" and rc == 0 and out["verification_status"] == "PASS", out
    assert m["lock_wait_s"] >= 12, m  # a lower bound: a slow machine can only make it longer
    assert os.path.exists(flag)


class _Clock:
    """The real `time` module, except that monotonic() reads a dial the test turns (UNI-3686)."""
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def test_the_check_is_timed_from_the_moment_the_lock_is_held(tmp):
    """A claim about durations is read off a virtual clock, never off how fast this machine ran."""
    clock, timeouts = _Clock(), []

    class Held:
        entry_position = 0

        def release(self):
            pass

    class QueuedTwelveSeconds:
        @staticmethod
        def acquire(path, wait_s=None, on_position=None, label=""):
            clock.now += 12  # longer than the criterion's 10 s limit
            return Held()

    def run_for_four_tenths_of_a_second(recipe, cwd=None, timeout=None):
        timeouts.append(timeout)
        clock.now += 0.4
        return 0, "ok" + chr(10)

    locked([crit("C1", "/usr/bin/true", timeout=10, lock=lock_file(tmp))])
    real = donectl.time, donectl._load_heavy_lock, donectl._run
    donectl.time, donectl._load_heavy_lock = clock, lambda: QueuedTwelveSeconds
    donectl._run = run_for_four_tenths_of_a_second
    try:
        out, rc = donectl.verify()
    finally:
        donectl.time, donectl._load_heavy_lock, donectl._run = real
    m = out["matrix"][0]
    assert timeouts == [10], timeouts
    assert m["lock_wait_s"] == 12.0, m
    assert m["duration_s"] == 0.4, ("queue time was counted as the check's time: %s" % m)
    assert m["evidence"] == "PROVEN" and rc == 0, m


def test_a_wait_past_the_cap_reports_did_not_run_never_failed_or_passed(tmp):
    lock = lock_file(tmp)
    flag = os.path.join(os.environ["HOME"], "ran.flag")
    locked([crit("C1", "/usr/bin/touch '%s'" % flag, timeout=30, lock=lock)])
    release = hold(lock, tmp)  # held until both verifies have returned
    wait_env(1)
    try:
        out, rc = donectl.verify()
        part, prc = donectl.verify(only=["C1"])
    finally:
        release()
    m = out["matrix"][0]
    assert m["evidence"] == "UNPROVEN" and m["result"] == "DID_NOT_RUN_LOCK_WAIT", m
    assert "did not run: lock wait" in m["reason"] and "exit_code" not in m, m
    assert rc == 1 and out["verification_status"] == "BLOCKED", out
    assert any("did not run: lock wait" in b for b in out["blockers"]), out["blockers"]
    assert not any("no recipe" in b for b in out["blockers"]), out["blockers"]
    assert prc == 1 and part["subset_result"] == "NOT_RUN", part
    assert donectl.status()["verification_status"] != "PASS"
    assert not os.path.exists(flag), "the recipe ran without the lock"


def test_a_lock_that_cannot_be_taken_never_runs_the_recipe(tmp):
    flag = os.path.join(os.environ["HOME"], "ran.flag")
    gone = os.path.join(tmp, "no-such-dir", "x.lock")
    locked([crit("C1", "/usr/bin/touch '%s'" % flag, lock=gone)])
    wait_env(20)
    out, rc = donectl.verify()
    m = out["matrix"][0]
    assert m["evidence"] == "UNPROVEN" and m["result"] == "DID_NOT_RUN_LOCK_ERROR", m
    assert rc == 1 and out["verification_status"] == "BLOCKED", out
    assert not os.path.exists(flag) and not os.path.exists(os.path.dirname(gone)), (
        "the recipe ran, or the helper created the missing directory")


def test_the_time_limit_still_applies_once_the_lock_is_held(tmp):
    locked([crit("C1", "/bin/sleep 5", timeout=1, lock=lock_file(tmp))])
    out, _ = donectl.verify()
    m = out["matrix"][0]
    assert m["evidence"] == "FAILED" and m["exit_code"] == 124, m


def test_the_lock_is_held_while_the_recipe_runs_and_released_after(tmp):
    lock = lock_file(tmp)
    # While C1 runs, a bare lockf on the same file must be refused (exit 75); after verify,
    # it must succeed.
    locked([crit("C1", "%s -k -t 0 '%s' /usr/bin/true; test $? -eq 75" % (LOCKF, lock),
                 lock=lock),
            crit("C2", "/bin/sleep 5", timeout=1, lock=lock),
            crit("C3", "/usr/bin/true", lock=lock)])
    wait_env(20)  # a leaked lock fails in 20 s, not 4 h
    out, _ = donectl.verify()
    assert [m["evidence"] for m in out["matrix"]] == ["PROVEN", "FAILED", "PROVEN"], out["matrix"]
    rc = subprocess.run([LOCKF, "-k", "-t", "0", lock, "/usr/bin/true"]).returncode
    assert rc == 0, "the lock was still held after verify returned"


def test_a_criterion_without_a_lock_runs_as_before(tmp):
    """No lock field: no queue, no lock_* fields, the recipe and its timer exactly as on main."""
    lock = lock_file(tmp)
    release = hold(lock, tmp)  # even with a lock file held elsewhere, nothing waits on it
    try:
        locked([crit("C1", "/usr/bin/true"), crit("C2", "/bin/sleep 5", timeout=1)])
        out, _ = donectl.verify()
    finally:
        release()
    for m in out["matrix"]:
        assert not any(k.startswith("lock") for k in m) and "result" not in m, m
    assert [m["evidence"] for m in out["matrix"]] == ["PROVEN", "FAILED"]
    assert out["matrix"][1]["exit_code"] == 124
    assert not os.path.exists(lock + ".queue")


def test_verify_inside_its_own_lock_is_refused_at_once(tmp):
    """UNI-3782: `heavy_lock.py run --lock X -- donectl verify` (or bare lockf) with a criterion
    locked on X waited on its own parent for up to 4 h, blocking every other session on X."""
    lock = lock_file(tmp)
    flag = os.path.join(os.environ["HOME"], "ran.flag")
    locked([crit("C1", "/usr/bin/touch '%s'" % flag, lock=lock)])
    wait_env(20)  # without the refusal verify sits out this whole cap and reports "lock wait"
    verify = [sys.executable, os.path.join(HERE, "donectl.py"), "verify"]
    for wrapper in ([sys.executable, os.path.join(HERE, "heavy_lock.py"), "run", "--lock", lock,
                     "--"], [LOCKF, "-k", lock]):
        p = subprocess.run(wrapper + verify, capture_output=True, text=True, timeout=120)
        out = json.loads(p.stdout)
        m = out["matrix"][0]
        assert m["evidence"] == "UNPROVEN" and m["result"] == "DID_NOT_RUN_LOCK_ERROR", m
        assert "nested lock" in m["reason"] and lock in m["reason"], m
        assert p.returncode == 1 and out["verification_status"] == "BLOCKED", out
        assert not os.path.exists(flag), "the recipe ran"
        assert heavy_lock.status(lock)["waiters"] == [], "verify left a ticket in the queue"
        assert subprocess.run([LOCKF, "-k", "-t", "0", lock, "/usr/bin/true"]).returncode == 0, (
            "the lock was still held after the wrapper exited")


def test_a_recipe_that_locks_the_lock_verify_holds_is_refused(tmp):
    lock = lock_file(tmp)
    flag = os.path.join(os.environ["HOME"], "ran.flag")
    recipe = "'%s' '%s' run --lock '%s' --wait 20 -- /usr/bin/touch '%s'" % (
        sys.executable, os.path.join(HERE, "heavy_lock.py"), lock, flag)
    locked([crit("C1", recipe, lock=lock, timeout=60)])
    out, rc = donectl.verify()
    m = out["matrix"][0]
    assert rc == 1 and m["evidence"] == "FAILED" and m["exit_code"] == 75, m
    assert "nested lock" in open(m["output_log"]).read(), m
    assert not os.path.exists(flag), "the nested command ran"


def test_a_bad_lock_field_is_refused_at_lock_time(tmp):
    work = os.path.join(os.getcwd(), ".claude", "done")
    for bad in ("relative.lock", "/a/../b.lock", "/a/b.lock/", "//a/b.lock", "/a/./b.lock",
                "", 5, None, True):
        shutil.rmtree(os.path.join(work, "work"), ignore_errors=True)
        open(os.path.join(work, "ACTIVE.json"), "w").write("{}")
        out, rc = locked([crit("C1", "/usr/bin/true", lock=bad)])
        assert rc == 2 and out.get("criteria_bad_lock") == ["C1"], (bad, out)


# Recipes chosen to give different results depending on lock state, file state, shell
# syntax and exit status. None depends on the caller's environment, which verify replaces.
PARITY_RECIPES = [
    "/usr/bin/true",
    "/usr/bin/false",
    "exit 0",
    "exit 3",
    "FOO=1 /usr/bin/true",
    "! /usr/bin/false",
    "/usr/bin/false || /usr/bin/true",
    "/usr/bin/true && /usr/bin/false",
    "/usr/bin/true\n/usr/bin/false",
    "/bin/test -e '{L}'",
    "/bin/test -e '{L}.queue'",
    "{LOCKF} -k -t 0 '{L}' /usr/bin/true",
    "{LOCKF} -t 0 '{L}' /usr/bin/true",
    "{LOCKF} -k -t 0 '{L}' /usr/bin/true; test $? -eq 75",
    "{LOCKF} -w -k -t 0 '{L}' /usr/bin/true",
    "{LOCKF} -k -t 999999999999999999999999999999 '{L}' /usr/bin/true",
    "{LOCKF} -k -t 0 '{D}/other.lock' /usr/bin/true",
]


def test_every_recipe_reads_as_it_does_bare_under_the_held_lock(tmp):
    """The parity oracle (founder ruling 24/11/2026): for any recipe, verify's result with a
    lock field equals running the same recipe bare while that lock is held. The bare run
    holds the lock through heavy_lock itself, the way verify does, then runs the recipe
    through /bin/sh with the environment verify gives it."""
    d = os.path.join(tmp, "locks")
    os.makedirs(d)
    crits, bare = [], {}
    for i, shape in enumerate(PARITY_RECIPES):
        lock = os.path.join(d, "p%d.lock" % i)
        recipe = shape.replace("{L}", lock).replace("{D}", d).replace("{LOCKF}", LOCKF)
        cid = "P%d" % i
        crits.append(crit(cid, recipe, lock=lock))
        with heavy_lock.acquire(lock, wait_s=20) as held:
            assert held is not None
            rc, _ = donectl._run(recipe, cwd=os.getcwd(), timeout=60)
        bare[cid] = rc
    locked(crits)
    wait_env(20)
    out, _ = donectl.verify()
    wrong = [(m["id"], m["recipe"], "bare rc", bare[m["id"]], "verify", m["evidence"])
             for m in out["matrix"] if (bare[m["id"]] == 0) != (m["evidence"] == "PROVEN")]
    assert not wrong, "verify differs from the bare run under the held lock: %s" % wrong
    assert all(m.get("exit_code") == bare[m["id"]] for m in out["matrix"]), out["matrix"]
    # Not vacuous: both outcomes occur, and the lock really was held during each recipe.
    assert {m["evidence"] for m in out["matrix"]} == {"PROVEN", "FAILED"}
    held_checks = [m for m in out["matrix"] if m["recipe"].endswith("test $? -eq 75")]
    assert held_checks and all(m["evidence"] == "PROVEN" for m in held_checks), held_checks


def test_no_recipe_is_parsed_or_rewritten(tmp):
    """The recipe verify runs is the contract's string, byte for byte, lockf prefix or not."""
    lock = lock_file(tmp)
    log = os.path.join(os.environ["HOME"], "argv.log")
    recipe = ("%s -k '%s' /bin/sh -c 'echo \"$0\" > \"%s\"' lockf-was-run"
              % (LOCKF, lock + ".inner", log))
    locked([crit("C1", recipe, lock=lock)])
    wait_env(20)
    out, rc = donectl.verify()
    assert rc == 0 and out["matrix"][0]["recipe"] == recipe, out
    assert open(log).read().strip() == "lockf-was-run"
    assert os.path.exists(lock + ".inner"), "the recipe's own lockf never ran"
    assert not hasattr(donectl, "_recipe_lock") and not hasattr(donectl, "_LOCKF_PREFIX")


def main():
    if not os.path.exists(LOCKF) or donectl._load_heavy_lock() is None:
        print("CANNOT RUN: needs %s and heavy_lock with fcntl.flock (macOS). Not a pass." % LOCKF)
        return 1
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    start_cwd = os.getcwd()
    home = os.environ.get("HOME")
    for name, fn in tests:
        tmp = tempfile.mkdtemp(prefix="donectl-lockwait-")
        try:
            make_repo(tmp)
            os.makedirs(os.environ["HOME"], exist_ok=True)
            fn(tmp)
            print("ok   " + name)
        except Exception:  # noqa: BLE001
            failed += 1
            print("FAIL " + name)
            traceback.print_exc()
        finally:
            os.environ.pop(donectl.LOCK_WAIT_ENV, None)
            for p in SPAWNED:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            del SPAWNED[:]
            os.chdir(start_cwd)
            if home is not None:
                os.environ["HOME"] = home
            shutil.rmtree(tmp, ignore_errors=True)
    print("%d/%d passed" % (len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
