"""RA-8753 finish-line checks. Each subcommand exits 0 only when its criterion holds.

Run from the repository root: python3 .claude/done/work/<id>/checks.py <name>
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = "96aa87e65968352e40e898a402a0aac92e0a548c"
VENV_PY = Path.home() / "Pi-Dev-Ops/.venv/bin/python"
CLEAN = [sys.executable, "-I",
         str(Path.home() / ".claude/skills/pr-release-gate/scripts/clean_env.py"), "--"]
GUARD_TESTS = "tests/test_autonomy_orphan_claim_guard.py"
TESTS = [GUARD_TESTS, "tests/test_autonomy_contract.py",
         "tests/test_autonomy_orphan_quota_recovery.py", "tests/test_autonomy_watchdog.py",
         "tests/test_autonomy_rate_limit_repair.py", "tests/test_blocking_io_off_loop_ra7845.py"]
CHANGED = {"app/server/autonomy.py", "app/server/autonomy_eligibility.py",
           "app/server/autonomy_orphan_queries.py", "app/server/autonomy_orphan_guard.py",
           "app/server/autonomy_orphan_support.py",
           "tests/test_autonomy_contract.py", "tests/test_autonomy_orphan_quota_recovery.py",
           "tests/test_autonomy_watchdog.py", GUARD_TESTS}
STATUS_LINE = 'if ((issue.get("state") or {}).get("name") or "") != CLAIM_STATUS_NAME:'
# Finish-line files this branch may add: the round-1 item and this one only.
DONE_DIRS = (".claude/done/work/w_270bef78134a/", ".claude/done/work/w_a2704a951e0f/",
             ".claude/done/work/" + Path(__file__).resolve().parent.name + "/")
AUTO, GUARD = "app/server/autonomy.py", "app/server/autonomy_orphan_guard.py"
# Review fixes: each undone alone must turn exactly its own named tests red.
REVIEW_MUTANTS = [
    ("fresh_read_comes_after", AUTO,
     "    label_id, label_error = _resolve_or_create_label_detail(\n"
     "        api_key, team_id, _BLOCKED_REASON_SESSION_LOST)\n"
     "    fresh = fresh_if_owner_gone(_gql, api_key, issue, owner_gone, _log_event)\n",
     "    fresh = fresh_if_owner_gone(_gql, api_key, issue, owner_gone, _log_event)\n"
     "    label_id, label_error = _resolve_or_create_label_detail(\n"
     "        api_key, team_id, _BLOCKED_REASON_SESSION_LOST)\n", GUARD_TESTS, 2),
    ("quoting_the_session", GUARD, "return body.startswith(SESSION_START_HEADING) and",
     "return SESSION_START_HEADING in body and", GUARD_TESTS, 2),
    ("live_session_seen_only", GUARD, '    if not owner_gone(issue):\n        return "live_session"\n', "",
     GUARD_TESTS, 2),
    # Review round 2 P1s and the rejected-write P2.
    ("transitions_to_blocked or label_failure_does_not_block", AUTO,
     'update = {"stateId": state_id, **({"addedLabelIds": [label_id]} if label_id else {})}',
     'update = {"stateId": state_id, "labelIds": [label_id] if label_id else []}',
     "tests/test_autonomy_contract.py", 2),
    ("resumes_during_the_scan", AUTO,
     "    return _live_session_ids(dict(_sessions))\n",
     "    cache = _current_live_ids.__dict__\n"
     "    return cache.setdefault(\"ids\", _live_session_ids(dict(_sessions)))\n",
     GUARD_TESTS, 2),
    ("rejected_move_is_not_reported", AUTO,
     'if not ((data or {}).get("issueUpdate") or {}).get("success"):', "if False:",
     "tests/test_autonomy_contract.py", 1),
]


def run(cmd, cwd=None):
    print("$", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)


def pytest(cwd, files):
    p = run(CLEAN + [str(VENV_PY), "-m", "pytest", *files, "-q", "-p", "no:cacheprovider",
                     "-rf"], cwd)
    tail = (p.stdout or "").strip().splitlines()[-1:] or [p.stderr.strip()[-300:]]
    print(tail[0])
    failed = re.search(r"(\d+) failed", tail[0])
    return p.returncode, int(failed.group(1)) if failed else 0


def scratch_tree(rev):
    ssd = Path("/Volumes/MacBook SSD EXT/claude-worktrees")  # checkouts live on the SSD
    root = Path(tempfile.mkdtemp(prefix="ra8753-", dir=ssd if ssd.is_dir() else None))
    tree = root / "wt"
    if run(["git", "worktree", "add", "-q", "--detach", str(tree), rev]).returncode:
        sys.exit("cannot create scratch worktree")
    return tree


def drop(tree):
    run(["git", "worktree", "remove", "--force", str(tree)])


def tests():
    code, _ = pytest(".", TESTS)
    return code


def red():
    """The final guard tests against the base code: at least 24 fail."""
    tree = scratch_tree(BASE)
    try:
        (tree / GUARD_TESTS).write_bytes(Path(GUARD_TESTS).read_bytes())
        code, failed = pytest(str(tree), [GUARD_TESTS])
        return 0 if code == 1 and failed >= 24 else 1
    finally:
        drop(tree)


def mutant():
    """Remove the one claim-status comparison; the guard tests must fail."""
    tree = scratch_tree("HEAD")
    try:
        guard = tree / "app/server/autonomy_orphan_guard.py"
        src = guard.read_text(encoding="utf-8")
        if src.count(STATUS_LINE) != 1:
            return 1
        guard.write_text(src.replace(STATUS_LINE, "if False:  # MUTANT"), encoding="utf-8")
        code, failed = pytest(str(tree), [GUARD_TESTS])
        return 0 if code == 1 and failed >= 9 else 1
    finally:
        drop(tree)


def mutant2():
    """Each review fix undone alone: exactly its named tests fail."""
    bad = 0
    for test, rel, old, new, test_file, expected in REVIEW_MUTANTS:
        tree = scratch_tree("HEAD")
        try:
            path = tree / rel
            src = path.read_text(encoding="utf-8")
            if src.count(old) != 1:
                print("anchor not found once:", test)
                bad = 1
                continue
            path.write_text(src.replace(old, new), encoding="utf-8")
            p = run(CLEAN + [str(VENV_PY), "-m", "pytest", test_file, "-q",
                             "-p", "no:cacheprovider", "-k", test], str(tree))
            hits = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED")]
            print(test, "failed nodes:", len(hits))
            bad |= 0 if p.returncode == 1 and len(hits) == expected else 1
        finally:
            drop(tree)
    return bad


def lint():
    a = run(["ruff", "check", "app/"]).returncode
    b = run(["ruff", "check", *sorted(f for f in CHANGED if f.startswith("tests/"))]).returncode
    return a or b


def size():
    a = run([sys.executable, ".github/scripts/file_length_lint.py"]).returncode
    b = run([sys.executable, ".github/scripts/function_length_lint.py"]).returncode
    return a or b


def scope():
    names = run(["git", "diff", "--name-only", BASE, "HEAD"]).stdout.split()
    extra = {n for n in names if n not in CHANGED and not n.startswith(DONE_DIRS)}
    print("outside scope:", sorted(extra) or "none")
    return 1 if extra or not CHANGED <= set(names) else 0


if __name__ == "__main__":
    checks = {"tests": tests, "red": red, "mutant": mutant, "mutant2": mutant2, "lint": lint,
              "size": size, "scope": scope}
    sys.exit(checks[sys.argv[1]]())
