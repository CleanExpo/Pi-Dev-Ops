"""Live-sync keeps the MacBook's live Senior Harness on main, safely (RA-8715).

From 12/11/2026 `~/.claude-worktrees` was a read-only folder of links to the external SSD. The
unversioned script built its staging copy there, so it could not move the live copy any more."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "senior-harness" / "scripts" / "live_sync.py"
GREEN = [{"status": "completed", "conclusion": "success"}]
DRIVER = """#!/bin/bash
cat > /dev/null
root=$(cd "$(dirname "$0")" && cd -P . && cd ../../.. && pwd -P)
echo "$root" >> "$REAL_HOME/proved"
[ ! -e "$root/dies" ] || exit 2
[ ! -e "$root/hangs" ] || { exec >&- 2>&-; sleep 30; }
if [ -e "$root/denies" ] || { [ -e "$root/denies-when-live" ] && [ "$(basename "$root")" = pdo-live-main ]; }; then
  echo '{"hookSpecificOutput": {"permissionDecision": "deny"}}'
fi
"""


def _env(home: Path, **extra: str) -> dict[str, str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SENIOR_HARNESS_"))}
    return dict(
        clean, HOME=str(home), REAL_HOME=str(home), SENIOR_HARNESS_SYNC_GH=str(home / "gh"),
        SENIOR_HARNESS_SYNC_PYTHON=str(home / "python"), **extra,
    )


def _git(home: Path, checkout: Path, *args: str) -> str:
    identity = ("-c", "user.email=test@example.com", "-c", "user.name=Test")
    done = subprocess.run(
        ["git", "-C", str(checkout), *identity, *args],
        check=True, env=_env(home), capture_output=True, text=True,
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
        _git(self.home, tmp_path, "init", "-q", "-b", "main", str(self.origin))
        self.old = self.commit("first")
        clone = tmp_path / "clone"
        _git(self.home, tmp_path, "clone", "-q", str(self.origin), str(clone))
        _git(self.home, clone, "worktree", "add", "-q", "--detach", str(self.live), self.old)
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
        _git(self.home, self.origin, "add", ".")
        _git(self.home, self.origin, "commit", "-qm", name)
        return _git(self.home, self.origin, "rev-parse", "HEAD")

    def head(self) -> str:
        return _git(self.home, self.live, "rev-parse", "HEAD")

    def proved(self) -> set[str]:
        log = self.home / "proved"
        return set(log.read_text(encoding="utf-8").split("\n")) - {""} if log.exists() else set()

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args], env=_env(self.home, **extra),
            capture_output=True, text=True, timeout=120,
        )
        assert "Traceback" not in result.stderr
        assert [p.name for p in self.ssd.iterdir()] == ["pdo-live-main"], "staging copy left behind"
        return result


@pytest.fixture
def mac(tmp_path: Path):
    made = Mac(tmp_path)
    yield made
    made.links.chmod(0o755)


def test_the_live_copy_moves_to_green_main_while_the_links_folder_is_read_only(mac: Mac) -> None:
    new = mac.commit("second")

    result = mac.run()

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.head() == new
    assert f"{mac.old[:8]} -> {new[:8]}" in result.stdout
    assert mac.proved() == {str(mac.live), str(mac.ssd / "pdo-live-stage")}
    assert f"--commit {new}" in (mac.home / "gh-args").read_text(encoding="utf-8")


def test_nothing_is_printed_or_proved_when_main_has_not_moved(mac: Mac) -> None:
    result = mac.run()

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert mac.proved() == set()


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [{"status": "in_progress", "conclusion": ""}],
        [{"status": "in_progress", "conclusion": "success"}],
        [{"status": "completed", "conclusion": "failure"}],
        [*GREEN, {"status": "completed", "conclusion": "cancelled"}],
    ],
)
def test_main_without_green_ci_is_not_applied(mac: Mac, runs: list[dict[str, str]]) -> None:
    mac.commit("second")
    mac.ci(runs)

    result = mac.run()

    assert (result.returncode, result.stdout) == (0, "")
    assert mac.head() == mac.old


def test_dry_run_proves_staging_and_leaves_the_live_copy(mac: Mac) -> None:
    mac.commit("second")

    result = mac.run("--dry-run")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "dry-run" in result.stdout
    assert mac.head() == mac.old
    assert mac.proved() == {str(mac.ssd / "pdo-live-stage")}


@pytest.mark.parametrize("fault", ["denies", "dies"])
def test_a_commit_that_fails_staging_never_reaches_the_live_copy(mac: Mac, fault: str) -> None:
    mac.commit(fault)

    result = mac.run()

    assert result.returncode == 1
    assert "NOT applied" in result.stdout
    assert mac.head() == mac.old
    assert str(mac.live) not in mac.proved()


def test_a_commit_that_fails_live_is_rolled_back(mac: Mac) -> None:
    mac.commit("denies-when-live")

    result = mac.run()

    assert result.returncode == 1
    assert "rolled back" in result.stdout
    assert mac.head() == mac.old


def test_an_error_after_the_move_also_rolls_back(mac: Mac) -> None:
    mac.commit("second")
    mac.tool("python", 'case "$3" in *pdo-live-main*) exit 9;; esac; mkdir -p "$3/bin" && touch "$3/bin/python"')

    result = mac.run()

    assert result.returncode == 1
    assert "rolled back" in result.stdout
    assert mac.head() == mac.old


def test_a_harness_that_hangs_is_a_failure_not_a_crash(mac: Mac) -> None:
    mac.commit("hangs")

    result = mac.run(SENIOR_HARNESS_SYNC_TIMEOUT="1")

    assert result.returncode == 1
    assert "NOT applied" in result.stdout
    assert mac.head() == mac.old


@pytest.mark.parametrize("name", ["first", "untracked"])
def test_a_live_copy_with_local_changes_is_left_alone(mac: Mac, name: str) -> None:
    mac.commit("second")
    _git(mac.home, mac.live, "config", "status.showUntrackedFiles", "no")
    (mac.live / name).write_text("hot fix", encoding="utf-8")

    result = mac.run()

    assert result.returncode == 1
    assert "local changes" in result.stdout
    assert mac.head() == mac.old
    assert (mac.live / name).read_text(encoding="utf-8") == "hot fix"


def test_a_link_to_another_copy_stops_the_sync(mac: Mac, tmp_path: Path) -> None:
    mac.commit("second")
    other = tmp_path / "other"
    other.mkdir()
    mac.skill.unlink()
    mac.skill.symlink_to(other)

    result = mac.run()

    assert result.returncode == 1
    assert str(other) in result.stdout
    assert mac.head() == mac.old


@pytest.mark.parametrize("kind", ["missing", "real folder"])
def test_a_slot_that_is_not_a_link_stops_the_sync(mac: Mac, kind: str) -> None:
    mac.commit("second")
    mac.skill.unlink()
    if kind == "real folder":
        mac.skill.mkdir()

    result = mac.run()

    assert result.returncode == 1
    assert "sync skipped" in result.stdout
    assert mac.head() == mac.old


@pytest.mark.parametrize("body", ["exit 4", "echo not-json", "echo '{}'"])
def test_unreadable_ci_is_a_reported_failure(mac: Mac, body: str) -> None:
    mac.commit("second")
    mac.tool("gh", body)

    result = mac.run()

    assert result.returncode == 1
    assert "live copy stays on" in result.stdout
    assert mac.head() == mac.old


def test_a_staging_copy_left_by_a_killed_run_is_replaced(mac: Mac) -> None:
    new = mac.commit("second")
    _git(mac.home, mac.live, "worktree", "add", "-q", "--detach", str(mac.ssd / "pdo-live-stage"), mac.old)

    result = mac.run()

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.head() == new


def test_a_folder_that_is_not_a_staging_copy_is_never_removed(mac: Mac) -> None:
    mac.commit("second")
    stray = mac.ssd / "pdo-live-stage"
    stray.mkdir()
    (stray / "work").write_text("someone's work", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(SCRIPT)], env=_env(mac.home), capture_output=True, text=True, timeout=120
    )

    assert result.returncode == 1, result.stdout
    assert (stray / "work").exists()
    assert mac.head() == mac.old


def test_an_inherited_git_dir_does_not_redirect_the_sync(mac: Mac, tmp_path: Path) -> None:
    new = mac.commit("second")
    decoy = tmp_path / "decoy"
    _git(mac.home, tmp_path, "init", "-q", str(decoy))

    result = mac.run(GIT_DIR=str(decoy / ".git"), GIT_WORK_TREE=str(decoy))

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.head() == new
