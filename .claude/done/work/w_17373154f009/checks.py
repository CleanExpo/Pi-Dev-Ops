"""Done-contract recipes for RA-7955. Usage: python checks.py redgreen|suite|scope|lint"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BASE = "da9a2063f82a17e7f76b0ee33ee5caa631542f8d"  # main when the work started
OLDER = "dfc1de40"  # the commit before it: the scope check's negative control
CHANGED = {"mesh/preflight.py", "tests/test_mesh_preflight.py"}
TEST_FILE = "tests/test_mesh_preflight.py"


def run(args, cwd=ROOT, **kw):
    return subprocess.run(args, cwd=cwd, check=False, **kw)


def pytest(cwd, *args):
    env = dict(os.environ, SCAN_WORKSPACE_ROOT=tempfile.mkdtemp(prefix="ra7955-ws-"),
               TAO_PASSWORD="ci-test-password", TAO_SESSION_SECRET="ci-session-secret-fixed-for-test",
               TAO_EVALUATOR_ENABLED="false", PYTHONDONTWRITEBYTECODE="1")
    done = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
               cwd=cwd, env=env, capture_output=True, text=True)
    print(done.stdout[-3000:], done.stderr[-1000:])
    return done


def redgreen():
    """The lost-login tests pass here, and fail against the preflight at BASE (run on a copy)."""
    green = pytest(ROOT, TEST_FILE, "-k", "lost_login")
    if green.returncode != 0 or " passed" not in green.stdout:
        sys.exit("lost-login tests do not pass on this tree")
    copy = Path(tempfile.mkdtemp(prefix="ra7955-red-"))
    try:
        for name in ("mesh", "tests"):
            shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
        old = run(["git", "show", f"{BASE}:mesh/preflight.py"], capture_output=True, text=True)
        if old.returncode != 0:
            sys.exit("could not read the old preflight")
        (copy / "mesh" / "preflight.py").write_text(old.stdout, encoding="utf-8")
        red = pytest(copy, TEST_FILE, "-k", "lost_login")
        if red.returncode != 1 or "agent exited 1" not in red.stdout:
            sys.exit("lost-login tests did not fail on the old preflight for the expected reason")
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    print("red on old, green on new")


def suite():
    files = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").glob("test_mesh_*.py"))
    if len(files) < 20:
        sys.exit(f"only {len(files)} mesh test files found")
    sys.exit(pytest(ROOT, *files).returncode)


def in_scope(base):
    done = run(["git", "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit("git diff failed")
    names = set(done.stdout.split())
    extra = {n for n in names - CHANGED if not n.startswith(".claude/done/work/")}
    return CHANGED <= names and not extra, names


def scope():
    ok, names = in_scope("origin/main")
    older_ok, _ = in_scope(OLDER)
    print("\n".join(sorted(names)))
    if older_ok:
        sys.exit("negative control did not fail: the scope check cannot see extra files")
    sys.exit(0 if ok else "files outside the allowed set, or an expected file is missing")


def lint():
    ruff = Path(sys.executable).with_name("ruff")
    sys.exit(run([str(ruff), "check", "--no-cache", *sorted(CHANGED)]).returncode)


if __name__ == "__main__":
    {"redgreen": redgreen, "suite": suite, "scope": scope, "lint": lint}[sys.argv[1]]()
