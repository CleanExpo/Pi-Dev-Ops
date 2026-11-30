#!/usr/bin/env python3
"""Keep the MacBook's live Senior Harness on CleanExpo/Pi-Dev-Ops main, safely (RA-8135, RA-8715).

~/.claude/skills/senior-harness must link into LIVE. Each run: fetch main. If main moved and
GitHub's CI for that exact commit succeeded, build a throwaway staging copy beside the real LIVE
checkout, prove the harness there (fresh fake session in a throwaway HOME), then move LIVE to that
commit and prove it again. Any failure after the move puts LIVE back on the old commit.
Prints nothing when there is nothing to do. Exit 0: current, moved, or main not green yet. Exit 1:
main was not applied, and the reason is printed.
Usage: live_sync.py [--dry-run]"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = Path.home()
LIVE = HOME / ".claude-worktrees" / "pdo-live-main"
LINK = HOME / ".claude" / "skills" / "senior-harness"
# ~/.claude-worktrees is a read-only folder of links to the SSD, so staging sits beside the real LIVE.
STAGE = LIVE.resolve().parent / "pdo-live-stage"
PYTHON = os.environ.get("SENIOR_HARNESS_SYNC_PYTHON", str(HOME / ".local/bin/python3.12"))
GH = os.environ.get("SENIOR_HARNESS_SYNC_GH", str(HOME / ".local/bin/gh"))
TIMEOUT = int(os.environ.get("SENIOR_HARNESS_SYNC_TIMEOUT", "60"))
REPO = "CleanExpo/Pi-Dev-Ops"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def run(*argv):
    done = subprocess.run(argv, capture_output=True, text=True, check=True, env=ENV)
    return done.stdout.strip()


def git(*args):
    return run("/usr/bin/git", "-C", str(LIVE), *args)


def ci_green(sha):
    runs = json.loads(run(GH, "run", "list", "--repo", REPO, "--commit", sha, "--workflow", "ci.yml",
                          "--json", "status,conclusion") or "[]")
    if not isinstance(runs, list):
        raise ValueError("unexpected CI answer from GitHub")
    return bool(runs) and all(r["status"] == "completed" and r["conclusion"] == "success" for r in runs)


def failures(root):
    """Return what stopped a normal session on this copy; empty means the harness let it work."""
    home = Path(tempfile.mkdtemp(prefix="sh-sync-", dir="/tmp"))
    try:
        if not (root / ".venv/bin/python").exists():
            run(PYTHON, "-m", "venv", str(root / ".venv"))
        link = home / ".claude/skills/senior-harness"
        link.parent.mkdir(parents=True)
        link.symlink_to(root / "skills/senior-harness")
        env = dict(ENV, HOME=str(home))
        env.pop("SENIOR_HARNESS_PYTHON", None)
        steps = [("SessionStart", {"source": "startup"}),
                 ("UserPromptSubmit", {"prompt": "Smoke test: list the files in this repository."}),
                 ("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git status --short"}}),
                 ("PreToolUse", {"tool_name": "Read", "tool_input": {"file_path": str(LIVE / "README.md")}}),
                 ("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": f"cd {STAGE}"}})]
        bad = []
        for event, extra in steps:
            payload = {"session_id": "live-sync-smoke", "cwd": str(LIVE), "hook_event_name": event, **extra}
            done = subprocess.run(
                ["bash", str(link / "scripts/run_setup_driver.sh"), "hook", "--surface", "claude",
                 "--event", event, "--allow-non-git"],
                input=json.dumps(payload), capture_output=True, text=True, env=env, cwd=LIVE, timeout=TIMEOUT)
            decision = ""
            if done.stdout.strip():
                try:
                    decision = json.loads(done.stdout).get("hookSpecificOutput", {}).get("permissionDecision", "")
                except (ValueError, AttributeError):
                    decision = "unparseable"
            if done.returncode != 0 or decision in ("deny", "unparseable"):
                bad.append(f"{event} rc={done.returncode} decision={decision} {done.stderr.strip()[:200]}")
        return bad
    except (OSError, subprocess.SubprocessError) as error:
        return [reason(error)]
    finally:
        shutil.rmtree(home, ignore_errors=True)


def reason(error):
    return f"{error} {(getattr(error, 'stderr', None) or '')}".strip()[:400]


def remove_stage():
    if STAGE.exists():
        git("worktree", "remove", "--force", str(STAGE))


def sync(dry, old):
    git("fetch", "-q", "origin", "main")
    new = git("rev-parse", "origin/main")
    if old == new or not ci_green(new):
        return 0
    if git("status", "--porcelain", "--untracked-files=all"):
        print(f"live copy has local changes; main {new[:8]} not applied")
        return 1
    remove_stage()
    git("worktree", "add", "--force", "--detach", "-q", str(STAGE), new)
    try:
        bad = failures(STAGE)
        if bad:
            print(f"main {new[:8]} NOT applied: staging smoke failed: " + " | ".join(bad))
            return 1
        if dry:
            print(f"dry-run: main {new[:8]} passes staging smoke; live stays on {old[:8]}")
            return 0
        git("checkout", "-q", "--detach", new)
        bad = failures(LIVE)
        if bad:
            git("checkout", "-q", "--detach", old)
            print(f"main {new[:8]} rolled back to {old[:8]}: live smoke failed: " + " | ".join(bad))
            return 1
        print(f"senior-harness live copy moved {old[:8]} -> {new[:8]}; smoke passed")
        return 0
    finally:
        remove_stage()


def main():
    if LINK.resolve() != (LIVE / "skills/senior-harness").resolve():
        where = os.readlink(LINK) if LINK.is_symlink() else "not a link"
        print(f"{LINK} does not point at {LIVE}; sync skipped. It is: {where}")
        return 1
    old = "unknown"
    try:
        old = git("rev-parse", "HEAD")
        return sync("--dry-run" in sys.argv, old)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        now = old
        try:
            now = git("rev-parse", "HEAD")
        except (OSError, subprocess.SubprocessError):
            now = "unknown"
        print(f"sync failed; live copy stays on {now[:8]}: {reason(error)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
