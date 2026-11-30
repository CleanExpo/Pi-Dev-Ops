"""Live-sync keeps the MacBook's live Senior Harness on main, safely (RA-8715).

From 12/11/2026 `~/.claude-worktrees` was a read-only folder of links to the external SSD. The
unversioned script built its staging copy there, so it could not move the live copy any more."""
from __future__ import annotations

import os
import shutil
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
    for proved in ({"live"}, set()):  # the first run ever proves the copy it found, later ones do not
        result = mac.run()
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
        assert mac.proved() == proved
        (mac.home / "proved").unlink(missing_ok=True)


@pytest.mark.parametrize(
    "runs",
    [
        [], [{"status": "in_progress", "conclusion": ""}], [{"status": "in_progress", "conclusion": "success"}],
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
    new = mac.commit("second")

    result = mac.run("--dry-run")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "dry-run" in result.stdout
    assert mac.head() == mac.old
    assert mac.proved() == {"staging"}
    mac.run()
    assert mac.head() == new


@pytest.mark.parametrize("fault", ["denies", "dies"])
def test_a_commit_that_fails_staging_never_reaches_the_live_copy(mac: Mac, fault: str) -> None:
    mac.commit(fault)

    result = mac.run()

    assert result.returncode == 1
    assert "NOT applied" in result.stdout
    assert mac.head() == mac.old


def test_a_commit_that_fails_live_is_rolled_back(mac: Mac) -> None:
    mac.commit("denies-when-live")

    result = mac.run()

    assert result.returncode == 1
    assert "rolled back" in result.stdout
    assert mac.head() == mac.old


def test_an_error_after_the_move_also_rolls_back(mac: Mac) -> None:
    assert mac.run().returncode == 0
    shutil.rmtree(mac.live / ".venv")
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


@pytest.mark.parametrize("unproved", [False, True])
@pytest.mark.parametrize("name", ["first", "untracked"])
def test_a_live_copy_with_local_changes_is_left_alone(mac: Mac, name: str, unproved: bool) -> None:
    head = mac.old
    if unproved:  # and its proof would fail, so only the local change keeps it where it is
        head = mac.interrupted_move()
        (mac.home / "live-is-broken").touch()
    mac.commit("third")
    git(mac.home, mac.live, "config", "status.showUntrackedFiles", "no")
    (mac.live / name).write_text("hot fix", encoding="utf-8")

    result = mac.run()

    assert result.returncode == 1
    assert "local changes" in result.stdout
    assert mac.head() == head
    assert (mac.live / name).read_text(encoding="utf-8") == "hot fix"


@pytest.mark.parametrize("kind", ["missing", "real folder", "another copy"])
def test_a_slot_that_is_not_a_link_to_the_live_copy_stops_the_sync(mac: Mac, kind: str) -> None:
    mac.commit("second")
    mac.skill.unlink()
    if kind != "missing":
        mac.skill.mkdir() if kind == "real folder" else mac.skill.symlink_to(mac.origin)

    result = mac.run()

    assert result.returncode == 1
    assert "sync skipped" in result.stdout
    assert kind != "another copy" or str(mac.origin) in result.stdout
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
    again = mac.run()
    assert (again.returncode, mac.head()) == (1, new), "an unproved copy must not go quiet"
    assert f"unproved {new[:8]}" in again.stdout
    assert (mac.live / "first").read_text(encoding="utf-8") == "hot-fix\n"


def test_a_copy_left_unproved_is_proved_by_the_next_run(mac: Mac) -> None:
    new = mac.interrupted_move()

    for proved in ({"live"}, set()):
        result = mac.run()
        assert (result.returncode, result.stdout, mac.head()) == (0, "", new)
        assert mac.proved() == proved
        (mac.home / "proved").unlink(missing_ok=True)


@pytest.mark.parametrize("later", ["", "mends"])
def test_a_copy_left_unproved_goes_back_when_its_proof_fails(mac: Mac, later: str) -> None:
    new = mac.interrupted_move()
    (mac.home / "live-is-broken").touch()
    if later:
        mac.commit(later)

    result = mac.run()

    assert result.returncode == 1
    assert f"{new[:8]} rolled back to {mac.old[:8]}" in result.stdout
    assert mac.head() == mac.old


def test_a_first_copy_that_fails_its_proof_is_reported_until_main_mends_it(mac: Mac) -> None:
    (mac.home / "live-is-broken").touch()

    for _ in range(2):
        result = mac.run()
        assert result.returncode == 1
        assert f"unproved {mac.old[:8]}" in result.stdout
        assert mac.head() == mac.old
    new = mac.commit("mends")
    assert (mac.run().returncode, mac.head()) == (0, new), "a broken copy must not block its own repair"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_proof_that_cannot_even_start_after_the_move_rolls_back(mac: Mac) -> None:
    assert mac.run().returncode == 0
    mac.commit("second")
    # Staging's proof closes the only temp folder; the live proof then cannot make its own.
    mac.tool("python", 'mkdir -p "$3/bin" && touch "$3/bin/python"; case "$3" in *stage*) chmod 500 "$HOME/tmp";; esac')
    (mac.home / "tmp").mkdir()

    try:
        result = mac.run(SENIOR_HARNESS_SYNC_TMP=str(mac.home / "tmp"))
    finally:
        (mac.home / "tmp").chmod(0o700)

    assert result.returncode == 1
    assert "rolled back" in result.stdout
    assert mac.head() == mac.old


@pytest.mark.parametrize("place", ["staging", "live"])
@pytest.mark.parametrize(
    "answer",
    [
        '{"decision": "block", "reason": "rejected", "hookSpecificOutput": {"hookEventName": "UserPromptSubmit"}}',
        '{"continue": false}',
        '{"hookSpecificOutput": {"permissionDecision": "ask"}}',
        '{"hookSpecificOutput": {"permissionDecision": "deny"}}',
        "[]", "not-json", "\\xff",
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
    assert mac.run().returncode == 0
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
