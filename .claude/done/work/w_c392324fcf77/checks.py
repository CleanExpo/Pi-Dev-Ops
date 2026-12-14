"""RA-9133 stall-watchdog flake finish line. Exit 0 means the statement is true."""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.getcwd()
PY = "/Users/phillmcgurk/Pi-Dev-Ops/.venv/bin/python"
TEST = ("tests/test_pytest_stall_watchdog.py::"
        "test_real_pytest_q_dots_arrive_through_the_pipe_and_keep_a_slow_run_alive")
SOURCE = "scripts/pytest_time_limit.py"
RESET = 'state["last"] = time.monotonic()'
WORK = ".claude/done/work/w_c392324fcf77/"


def run(cmd, cwd=ROOT, timeout=900):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False, timeout=timeout)


def pytest(args, cwd=ROOT):
    return run([PY, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=line", *args], cwd)


def last(out):
    return (out.stdout.strip().splitlines() or [out.stderr[-200:]])[-1]


def loaded():
    """Three runs, each beside 12 busy CPU loops, all pass."""
    spinners = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(12)]
    try:
        results = [pytest([TEST]) for _ in range(3)]
    finally:
        for proc in spinners:
            proc.kill()
            proc.wait()
    codes = [r.returncode for r in results]
    return codes == [0, 0, 0], "exits under load %s; %s" % (codes, last(results[-1]))


def mutant():
    """With progress no longer resetting the clock, the test fails (in a copy, never the real file)."""
    copy = tempfile.mkdtemp(prefix="ra9133-mutant-")
    try:
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=ROOT, capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", copy], input=archive.stdout, check=True)
        path = os.path.join(copy, SOURCE)
        text = open(path).read()
        if text.count(RESET) != 1:
            return False, "the progress reset line is not unique in %s" % SOURCE
        open(path, "w").write(text.replace(RESET, "pass  # mutant"))
        out = pytest([TEST], cwd=copy)
        # A collection error is not a kill: only "1 failed" proves the test caught the mutant.
        return out.returncode == 1 and "1 failed" in last(out), "mutant exit %s; %s" % (out.returncode, last(out))
    finally:
        shutil.rmtree(copy, ignore_errors=True)


def suite():
    out = pytest(["tests/test_pytest_stall_watchdog.py", "tests/test_pytest_stall_watchdog_cleanup.py"])
    return out.returncode == 0, last(out)


def scope():
    changed = set(run(["git", "diff", "--name-only", "origin/main...HEAD"]).stdout.split())
    extra = {p for p in changed if p != "tests/test_pytest_stall_watchdog.py" and not p.startswith(WORK)}
    return "tests/test_pytest_stall_watchdog.py" in changed and not extra, "changed %s" % sorted(changed)


CHECKS = {"loaded": loaded, "mutant": mutant, "suite": suite, "scope": scope}

if __name__ == "__main__":
    try:
        passed, said = CHECKS[sys.argv[1]]()
    except (OSError, subprocess.SubprocessError) as error:
        passed, said = False, str(error)
    print(("PASS " if passed else "FAIL ") + str(said))
    sys.exit(0 if passed else 1)
