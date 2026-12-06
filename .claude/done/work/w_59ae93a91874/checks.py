"""RA-8937 unfreeze finish line. Read-only; exit 0 means the statement is true."""
import os
import subprocess
import sys

ROOT = os.getcwd()
PY = "/Volumes/Mini Mini 2T Storage/hot/scratch/pdo-ra7955-venv/bin/python"
RELEASED = "app/server/cron_watchdog_mesh.py"
MANIFEST = ".github/frozen-paths.txt"
FLOOR_FILES = (".github/workflows/ci.yml", "scripts/handoff-loop.sh")
ALLOWED = {MANIFEST, *FLOOR_FILES}
WORK = ".claude/done/work/w_59ae93a91874/"


def run(cmd):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False, timeout=600)


def git(*args):
    out = run(["git", "--no-optional-locks", *args])
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[-200:])
    return out.stdout


def base():
    return git("merge-base", "origin/main", "HEAD").strip()


def patterns(rev):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import check_frozen_paths as guard

    return guard, guard.parse_manifest(git("show", "%s:%s" % (rev, MANIFEST)))


def frozen(rev):
    guard, pats = patterns(rev)
    tracked = git("ls-tree", "-r", "--name-only", rev).splitlines()
    return {p for p in tracked if any(guard.matches(pat, p) for pat in pats)}


def release():
    start = base()
    before, after = frozen(start), frozen("HEAD")
    removed = set(patterns(start)[1]) - set(patterns("HEAD")[1])
    added = set(patterns("HEAD")[1]) - set(patterns(start)[1])
    ok = before - after == {RELEASED} and not after - before and removed == {RELEASED} and not added
    return ok, "released %s, newly frozen %s, patterns removed %s added %s" % (
        sorted(before - after), sorted(after - before), sorted(removed), sorted(added))


def floor():
    for path in FLOOR_FILES:
        text = git("show", "HEAD:%s" % path)
        if "--min-files 90" not in text or "--min-files 91" in text:
            return False, "floor is not 90 in %s" % path
    codes = [run([sys.executable, "-B", "scripts/check_frozen_paths.py", "--verify-manifest", "--min-files", n]).returncode
             for n in ("90", "91")]
    return codes == [0, 1], "verify-manifest at 90 and 91 exited %s" % codes


def tests():
    out = run([PY, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_check_frozen_paths.py"])
    last = (out.stdout.strip().splitlines() or [out.stderr[-200:]])[-1]
    return out.returncode == 0, last


def scope():
    changed = set(git("diff", "--name-only", "origin/main...HEAD").splitlines())
    extra = {p for p in changed - ALLOWED if not p.startswith(WORK)}
    missing = ALLOWED - changed
    return not extra and not missing, "unexpected %s, missing %s" % (sorted(extra), sorted(missing))


CHECKS = {"release": release, "floor": floor, "tests": tests, "scope": scope}

if __name__ == "__main__":
    try:
        passed, said = CHECKS[sys.argv[1]]()
    except (RuntimeError, OSError) as error:
        passed, said = False, str(error)
    print(("PASS " if passed else "FAIL ") + str(said))
    sys.exit(0 if passed else 1)
