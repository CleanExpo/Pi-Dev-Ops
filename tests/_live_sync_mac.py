"""A stand-in MacBook for the live-sync guard tests (RA-8715)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "senior-harness" / "scripts" / "live_sync.py"
GREEN = [{"status": "completed", "conclusion": "success"}]
DRIVER = """#!/bin/bash
cat > /dev/null
root=$(cd "$(dirname "$0")" && cd -P . && cd ../../.. && pwd -P)
echo "$root" >> "$REAL_HOME/proved"
[ ! -e "$root/dies" ] || exit 2
if [ -e "$REAL_HOME/live-is-broken" ] && [ ! -e "$root/mends" ] && [ "$(basename "$root")" = pdo-live-main ]; then exit 3; fi
[ ! -e "$root/hangs" ] || { exec >&- 2>&-; sleep 30; }
if [ -e "$root/denies" ] || { [ -e "$root/denies-when-live" ] && [ "$(basename "$root")" = pdo-live-main ]; }; then
  echo '{"hookSpecificOutput": {"permissionDecision": "deny"}}'
fi
"""


def env(home: Path, **extra: str) -> dict[str, str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SENIOR_HARNESS_"))}
    return dict(
        clean, HOME=str(home), REAL_HOME=str(home), SENIOR_HARNESS_SYNC_GH=str(home / "gh"),
        SENIOR_HARNESS_SYNC_PYTHON=str(home / "python"), **extra,
    )


def git(home: Path, checkout: Path, *args: str) -> str:
    identity = ("-c", "user.email=test@example.com", "-c", "user.name=Test")
    done = subprocess.run(
        ["git", "-C", str(checkout), *identity, *args],
        check=True, env=env(home), capture_output=True, text=True,
    )
    return done.stdout.strip()


class Mac:
    """A home laid out like the MacBook: links in a read-only folder, checkouts on the SSD."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.ssd = tmp_path / "SSD EXT" / "claude-worktrees"
        self.origin = tmp_path / "origin"
        self.live = self.ssd / "pdo-live-main"
        self.links = self.home / ".claude-worktrees"
        self.skill = self.home / ".claude" / "skills" / "senior-harness"
        self.ssd.mkdir(parents=True)
        self.links.mkdir(parents=True)
        self.skill.parent.mkdir(parents=True)
        driver = self.origin / "skills" / "senior-harness" / "scripts" / "run_setup_driver.sh"
        driver.parent.mkdir(parents=True)
        driver.write_text(DRIVER, encoding="utf-8")
        (self.origin / ".gitignore").write_text(".venv\n", encoding="utf-8")
        git(self.home, tmp_path, "init", "-q", "-b", "main", str(self.origin))
        self.old = self.commit("first")
        clone = tmp_path / "clone"
        git(self.home, tmp_path, "clone", "-q", str(self.origin), str(clone))
        git(self.home, clone, "worktree", "add", "-q", "--detach", str(self.live), self.old)
        (self.links / "pdo-live-main").symlink_to(self.live)
        self.skill.symlink_to(self.links / "pdo-live-main" / "skills" / "senior-harness")
        self.tool("python", 'mkdir -p "$3/bin" && touch "$3/bin/python"')
        self.ci(GREEN)
        self.links.chmod(0o555)

    def tool(self, name: str, body: str) -> None:
        path = self.home / name
        path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def ci(self, runs: list[dict[str, str]]) -> None:
        self.tool("gh", f"printf '%s\\n' \"$*\" > \"$HOME/gh-args\"\necho '{json.dumps(runs)}'")

    def commit(self, name: str) -> str:
        (self.origin / name).write_text(name, encoding="utf-8")
        git(self.home, self.origin, "add", ".")
        git(self.home, self.origin, "commit", "-qm", name)
        return git(self.home, self.origin, "rev-parse", "HEAD")

    def interrupted_move(self) -> str:
        """Leave the live copy on main's commit with no proof, as a killed run does."""
        assert self.run().returncode == 0
        new = self.commit("second")
        git(self.home, self.live, "fetch", "-q", "origin", "main")
        git(self.home, self.live, "checkout", "-q", "--detach", new)
        (self.home / "proved").unlink()
        return new

    def head(self) -> str:
        return git(self.home, self.live, "rev-parse", "HEAD")

    def proved(self) -> set[str]:
        """The copies the harness ran in: `live`, or `staging` beside it."""
        log = self.home / "proved"
        roots = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        assert all(Path(root).parent == self.ssd for root in roots)
        return {"live" if root == str(self.live) else "staging" for root in roots}

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        before = sorted(self.ssd.iterdir())
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args], env=env(self.home, **extra),
            capture_output=True, text=True, timeout=120,
        )
        assert sorted(self.ssd.iterdir()) == before, "staging copy left behind or another folder removed"
        assert "Traceback" not in result.stderr
        return result
