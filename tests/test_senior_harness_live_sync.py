"""Live-sync keeps the MacBook's live Senior Harness on main, safely (RA-8715).

From 12/11/2026 `~/.claude-worktrees` was a read-only folder of links to the external SSD. The
unversioned script built its staging copy there, so it could not move the live copy any more."""
from __future__ import annotations

from pathlib import Path

import pytest

from _live_sync_mac import DRIVER, GREEN, Mac, git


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
    assert mac.proved() == {"live", "staging"}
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
    assert mac.proved() == {"staging"}


@pytest.mark.parametrize("fault", ["denies", "dies"])
def test_a_commit_that_fails_staging_never_reaches_the_live_copy(mac: Mac, fault: str) -> None:
    mac.commit(fault)

    result = mac.run()

    assert result.returncode == 1
    assert "NOT applied" in result.stdout
    assert mac.head() == mac.old
    assert mac.proved() == {"staging"}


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
    git(mac.home, mac.live, "config", "status.showUntrackedFiles", "no")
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


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
@pytest.mark.parametrize("kind", ["worktree", "folder"])
def test_a_folder_this_run_did_not_create_is_never_removed(mac: Mac, kind: str, args: tuple[str, ...]) -> None:
    mac.commit("second")
    stray = mac.ssd / "pdo-live-stage"
    if kind == "worktree":
        git(mac.home, mac.live, "worktree", "add", "-q", "--detach", str(stray), mac.old)
    else:
        stray.mkdir()
    (stray / "personal-notes").write_text("someone's work", encoding="utf-8")

    result = mac.run(*args)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (stray / "personal-notes").read_text(encoding="utf-8") == "someone's work"


def test_a_rollback_git_refuses_is_reported_and_keeps_the_local_change(mac: Mac) -> None:
    driver = mac.origin / "skills" / "senior-harness" / "scripts" / "run_setup_driver.sh"
    edit = 'if [ "$(basename "$root")" = pdo-live-main ]; then echo hot-fix > "$root/first"; exit 2; fi\n'
    driver.write_text(DRIVER + edit, encoding="utf-8")
    (mac.origin / "first").write_text("changed on main", encoding="utf-8")
    new = mac.commit("second")

    result = mac.run()

    assert result.returncode == 1
    assert f"ROLLBACK FAILED: live copy is on unproved {new[:8]}" in result.stdout
    assert mac.head() == new
    assert (mac.live / "first").read_text(encoding="utf-8") == "hot-fix\n"


@pytest.mark.parametrize("place", ["staging", "live"])
@pytest.mark.parametrize(
    "answer",
    [
        '{"decision": "block", "reason": "rejected", "hookSpecificOutput": {"hookEventName": "UserPromptSubmit"}}',
        '{"continue": false}',
        '{"hookSpecificOutput": {"permissionDecision": "ask"}}',
        '{"hookSpecificOutput": {"permissionDecision": "deny"}}',
        "[]",
        "not-json",
        "\\xff",
    ],
)
def test_any_answer_that_stops_a_session_fails_the_proof(mac: Mac, answer: str, place: str) -> None:
    driver = mac.origin / "skills" / "senior-harness" / "scripts" / "run_setup_driver.sh"
    when = "true" if place == "staging" else '[ "$(basename "$root")" = pdo-live-main ]'
    driver.write_text(DRIVER + f"if {when}; then printf '{answer}'; fi\n", encoding="utf-8")
    mac.commit("second")

    result = mac.run()

    assert result.returncode == 1
    assert ("NOT applied" if place == "staging" else "rolled back") in result.stdout
    assert mac.head() == mac.old


@pytest.mark.parametrize("value", ["banana", "0", "-1", ""])
def test_a_bad_time_limit_is_a_reported_failure(mac: Mac, value: str) -> None:
    mac.commit("second")

    result = mac.run(SENIOR_HARNESS_SYNC_TIMEOUT=value)

    assert result.returncode == 1
    assert "NOT applied" in result.stdout
    assert mac.head() == mac.old


def test_an_inherited_git_dir_does_not_redirect_the_sync(mac: Mac, tmp_path: Path) -> None:
    new = mac.commit("second")
    decoy = tmp_path / "decoy"
    git(mac.home, tmp_path, "init", "-q", str(decoy))

    result = mac.run(GIT_DIR=str(decoy / ".git"), GIT_WORK_TREE=str(decoy))

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.head() == new
