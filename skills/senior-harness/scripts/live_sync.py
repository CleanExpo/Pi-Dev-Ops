#!/usr/bin/env python3
"""Keep the MacBook's live Senior Harness on CleanExpo/Pi-Dev-Ops main, safely (RA-8135, RA-8715).

~/.claude/skills/senior-harness must link into LIVE, or be a local copy of LIVE made by the
installer (RA-9087: the claude-stable startup check refuses links to an external volume). After
a run that leaves LIVE on a proved commit, local copies are refreshed to it. Each run: fetch main. If main moved and
GitHub's CI for that exact commit succeeded, build a throwaway staging copy beside the real LIVE
checkout, prove the harness there (fresh fake session in a throwaway HOME), then move LIVE to that
commit and prove it again. PROVED, a ref private to LIVE, names the last commit that passed; a run
that finds LIVE on any other commit proves it first or returns to PROVED, so an interrupted or
failed move cannot go quiet. If a file changed meanwhile it is kept, and every run reports it.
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
PYTHON = os.environ.get("SENIOR_HARNESS_SYNC_PYTHON", str(HOME / ".local/bin/python3.12"))
GH = os.environ.get("SENIOR_HARNESS_SYNC_GH", str(HOME / ".local/bin/gh"))
REPO = "CleanExpo/Pi-Dev-Ops"
PROVED = "refs/worktree/senior-harness-live-sync-proved"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
MARKER = ".pi-dev-ops-installed-copy"
SKILLS = ("senior-harness", "model-router", "unlazy")


def marker_field(slot, field):
    """A field from an installed copy's marker, or None when the slot is not such a copy."""
    marker = slot / MARKER
    if slot.is_symlink() or not marker.is_file():
        return None
    for line in marker.read_text(encoding="utf-8").splitlines():
        if line.startswith(field + "="):
            return line[len(field) + 1:]
    return None


def copy_of_live(slot, skill):
    source = marker_field(slot, "source")
    return source is not None and Path(source).resolve() == (LIVE / "skills" / skill).resolve()


def follows_live():
    if LINK.is_symlink():
        return LINK.resolve() == (LIVE / "skills/senior-harness").resolve()
    return copy_of_live(LINK, "senior-harness")


def refresh_copies(commit):
    """Bring each local copy of LIVE to `commit`; return the skills that changed."""
    changed = []
    for skill in SKILLS:
        slot = LINK.parent / skill
        if not copy_of_live(slot, skill) or marker_field(slot, "commit") == commit:
            continue
        source = (LIVE / "skills" / skill).resolve()
        stage = LINK.parent / f".{skill}.sync.{os.getpid()}"
        saved = LINK.parent / f".{skill}.previous.{os.getpid()}"
        shutil.rmtree(stage, ignore_errors=True)
        shutil.copytree(source, stage, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        (stage / MARKER).write_text(f"source={source}\ncommit={commit}\n", encoding="utf-8")
        slot.rename(saved)
        try:
            stage.rename(slot)
        except OSError:
            saved.rename(slot)
            shutil.rmtree(stage, ignore_errors=True)
            raise
        shutil.rmtree(saved, ignore_errors=True)
        changed.append(skill)
    return changed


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


def stops(text):
    """Does this hook answer stop a session? An empty answer lets it carry on."""
    if not text.strip():
        return False
    answer = json.loads(text)
    decision = answer.get("hookSpecificOutput", {}).get("permissionDecision", "allow")
    return decision != "allow" or answer.get("decision") == "block" or answer.get("continue") is False


def failures(root, stage):
    """Return what stopped a normal session on this copy; empty means the harness let it work."""
    try:
        return probe(root, stage)
    except Exception as error:  # whatever went wrong, the copy is not proved
        return [reason(error)]


def probe(root, stage):
    home = Path(tempfile.mkdtemp(prefix="sh-sync-", dir=os.environ.get("SENIOR_HARNESS_SYNC_TMP", "/tmp")))
    try:
        timeout = int(os.environ.get("SENIOR_HARNESS_SYNC_TIMEOUT", "60"))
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
                 ("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": f"cd {stage}"}})]
        bad = []
        for event, extra in steps:
            payload = {"session_id": "live-sync-smoke", "cwd": str(LIVE), "hook_event_name": event, **extra}
            done = subprocess.run(
                ["bash", str(link / "scripts/run_setup_driver.sh"), "hook", "--surface", "claude",
                 "--event", event, "--allow-non-git"],
                input=json.dumps(payload), capture_output=True, text=True, env=env, cwd=LIVE, timeout=timeout)
            if done.returncode != 0 or stops(done.stdout):
                bad.append(f"{event} rc={done.returncode} {done.stdout.strip()[:200]} {done.stderr.strip()[:200]}")
        return bad
    finally:
        shutil.rmtree(home, ignore_errors=True)


def reason(error):
    return f"{type(error).__name__}: {error} {(getattr(error, 'stderr', None) or '')}".strip()[:400]


def local_changes():
    return git("status", "--porcelain", "--untracked-files=all")


def settle(commit, fallback, stage):
    """LIVE is on `commit`: record it as proved, or go back to `fallback`. True when proved."""
    bad = failures(LIVE, stage)
    if not bad:
        git("update-ref", PROVED, commit)
        return True
    if not fallback:
        print(f"live copy is on unproved {commit[:8]} and no proved commit is recorded: " + " | ".join(bad))
        return False
    try:
        git("checkout", "-q", "--detach", fallback)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"ROLLBACK FAILED: live copy is on unproved {commit[:8]}: {reason(error)}; smoke: " + " | ".join(bad))
        return False
    print(f"main {commit[:8]} rolled back to {fallback[:8]}: live smoke failed: " + " | ".join(bad))
    return False


def sync(dry, old):
    proved = git("for-each-ref", "--format=%(objectname)", PROVED)
    unproved = False
    if old != proved and not dry:
        if proved and local_changes():
            print(f"live copy is on unproved {old[:8]} and has local changes; nothing was moved")
            return 1
        unproved = not settle(old, proved, LIVE)
        if unproved and proved:
            return 1
    git("fetch", "-q", "origin", "main")
    new = git("rev-parse", "origin/main")
    if old == new or not ci_green(new):
        return int(unproved)
    if local_changes():
        print(f"live copy has local changes; main {new[:8]} not applied")
        return 1
    # ~/.claude-worktrees is a read-only folder of links to the SSD, so staging sits beside the real
    # LIVE, under a name only this run has: nothing it did not create is ever removed.
    stage = Path(tempfile.mkdtemp(prefix="pdo-live-stage-", dir=LIVE.resolve().parent))
    try:
        git("worktree", "add", "--detach", "-q", str(stage), new)
        bad = failures(stage, stage)
        if bad:
            print(f"main {new[:8]} NOT applied: staging smoke failed: " + " | ".join(bad))
            return 1
        if dry:
            print(f"dry-run: main {new[:8]} passes staging smoke; live stays on {old[:8]}")
            return 0
        git("checkout", "-q", "--detach", new)
        if not settle(new, old, stage):
            return 1
        print(f"senior-harness live copy moved {old[:8]} -> {new[:8]}; smoke passed")
        return 0
    finally:
        if (stage / ".git").exists():
            git("worktree", "remove", "--force", str(stage))
        else:
            stage.rmdir()


def describe_slot():
    if LINK.is_symlink():
        return os.readlink(LINK)
    source = marker_field(LINK, "source")
    return f"a local copy of {source}" if source else "not a link"


def sync_and_refresh(dry, old):
    status = sync(dry, old)
    if status != 0 or dry or LINK.is_symlink():
        return status
    head = git("rev-parse", "HEAD")
    if head != git("for-each-ref", "--format=%(objectname)", PROVED):
        return status
    changed = refresh_copies(head)
    if changed:
        print(f"local copies refreshed to {head[:8]}: " + ", ".join(changed))
    return status


def main():
    if not follows_live():
        print(f"{LINK} does not point at {LIVE}; sync skipped. It is: {describe_slot()}")
        return 1
    old = "unknown"
    try:
        old = git("rev-parse", "HEAD")
        return sync_and_refresh("--dry-run" in sys.argv, old)
    except Exception as error:  # the schedule must see one printed reason, never a bare traceback
        try:
            now = git("rev-parse", "HEAD")
        except (OSError, subprocess.SubprocessError):
            now = "unknown"
        print(f"sync failed; live copy stays on {now[:8]}: {reason(error)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
