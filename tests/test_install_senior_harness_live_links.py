"""The installer must not move a live link to another copy by surprise (RA-8715).

On 28/11 and 29/11/2026 an installer run from one Pi-Dev-Ops checkout moved the three
senior-harness links away from another one, whose uncommitted files were a live fix."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = REPO_ROOT / "skills" / "senior-harness" / "scripts" / "install_senior_harness.sh"
HOSTS = (".codex", ".claude", ".agents")
SKILLS = ("senior-harness", "model-router", "unlazy")
FLAG = "--move-live-links"


def _env(home: Path, **extra: str) -> dict[str, str]:
    # No inherited GIT_*: fixtures must never reach the repository running the suite.
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return dict(clean, HOME=str(home), **extra)


def _git(home: Path, checkout: Path, *args: str) -> None:
    identity = ("-c", "user.email=test@example.com", "-c", "user.name=Test")
    subprocess.run(
        ["git", "-C", str(checkout), *identity, *args],
        check=True, env=_env(home), capture_output=True,
    )


def _run(home: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(INSTALLER), *args], env=_env(home, **extra), capture_output=True, text=True
    )


def _snapshot(home: Path) -> dict[str, str]:
    slots = [home / host / "skills" / skill for host in HOSTS for skill in SKILLS]
    slots.append(home / ".local" / "bin" / "pi-ceo-harness")
    return {str(slot): os.readlink(slot) for slot in slots if slot.is_symlink()}


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def live(tmp_path: Path, home: Path) -> Path:
    """A second, clean checkout that every slot and the entry launcher link to."""
    checkout = tmp_path / "live checkout"
    for skill in SKILLS:
        (checkout / "skills" / skill).mkdir(parents=True)
        (checkout / "skills" / skill / "SKILL.md").write_text("live\n", encoding="utf-8")
    entry = checkout / "scripts" / "pi-ceo-harness"
    entry.parent.mkdir()
    entry.write_text("#!/bin/sh\n", encoding="utf-8")
    _git(home, tmp_path, "init", "-q", str(checkout))
    _git(home, checkout, "add", ".")
    _git(home, checkout, "commit", "-qm", "live")
    for host in HOSTS:
        (home / host / "skills").mkdir(parents=True)
        for skill in SKILLS:
            (home / host / "skills" / skill).symlink_to(checkout / "skills" / skill)
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "pi-ceo-harness").symlink_to(entry)
    return checkout


@pytest.mark.parametrize("args", [(), ("--dry-run",), ("--entry-only",), ("--entry-only", "--dry-run")])
def test_a_live_link_is_not_moved_without_the_flag(home: Path, live: Path, args: tuple[str, ...]) -> None:
    before = _snapshot(home)

    result = _run(home, *args)

    assert result.returncode == 3, result.stdout
    assert FLAG in result.stderr
    assert str(live) in result.stderr and str(REPO_ROOT) in result.stderr
    assert _snapshot(home) == before


def test_one_live_link_in_the_last_root_leaves_the_empty_roots_untouched(home: Path, live: Path) -> None:
    for host in (".codex", ".claude"):
        for skill in SKILLS:
            (home / host / "skills" / skill).unlink()
    (home / ".local" / "bin" / "pi-ceo-harness").unlink()
    before = _snapshot(home)

    result = _run(home)

    assert result.returncode == 3, result.stdout
    assert _snapshot(home) == before


def test_the_entry_launcher_link_alone_is_protected(home: Path, live: Path) -> None:
    for host in HOSTS:
        for skill in SKILLS:
            (home / host / "skills" / skill).unlink()
    before = _snapshot(home)

    result = _run(home)

    assert result.returncode == 3, result.stdout
    assert _snapshot(home) == before


@pytest.mark.parametrize("args", [(FLAG,), (FLAG, "--dry-run")])
def test_the_flag_moves_links_off_a_clean_checkout(home: Path, live: Path, args: tuple[str, ...]) -> None:
    before = _snapshot(home)

    result = _run(home, *args)

    assert result.returncode == 0, result.stderr
    # Seven links move; Claude's three slots become local copies (RA-9087).
    assert result.stdout.count("UPDATE  ") == 7
    assert result.stdout.count("COPY    ") == 3
    after = _snapshot(home)
    if "--dry-run" in args:
        assert after == before
    else:
        assert all(target.startswith(f"{REPO_ROOT}/") for target in after.values())
        copied = home / ".claude" / "skills" / "senior-harness"
        assert copied.is_dir() and not copied.is_symlink()


def test_the_flag_moves_the_entry_link_with_entry_only(home: Path, live: Path) -> None:
    before = _snapshot(home)

    result = _run(home, "--entry-only", FLAG)

    assert result.returncode == 0, result.stderr
    changed = {slot for slot, target in _snapshot(home).items() if target != before[slot]}
    assert changed == {str(home / ".local" / "bin" / "pi-ceo-harness")}


def _modify(live: Path, home: Path) -> None:
    (live / "skills" / "senior-harness" / "SKILL.md").write_text("hot fix\n", encoding="utf-8")


def _stage(live: Path, home: Path) -> None:
    _modify(live, home)
    _git(home, live, "add", ".")


def _untracked(live: Path, home: Path) -> None:
    # Git must not be talked out of reporting it by the checkout's own settings.
    _git(home, live, "config", "status.showUntrackedFiles", "no")
    (live / "skills" / "senior-harness" / "fix.py").write_text("hot fix\n", encoding="utf-8")


def _elsewhere(live: Path, home: Path) -> None:
    (live / "app.py").write_text("the skill imports from outside its folder\n", encoding="utf-8")


def _ignored(live: Path, home: Path) -> None:
    # Only this skill's files are unknown to Git, and Git status reports nothing.
    _git(home, live, "rm", "-rq", "--cached", "skills/senior-harness")
    (live / ".gitignore").write_text("skills/senior-harness\n", encoding="utf-8")
    _git(home, live, "add", ".gitignore")
    _git(home, live, "commit", "-qm", "ignore the skill")


def _assume_unchanged(live: Path, home: Path) -> None:
    _git(home, live, "update-index", "--assume-unchanged", "skills/senior-harness/SKILL.md")
    _modify(live, home)


def _skip_worktree(live: Path, home: Path) -> None:
    _git(home, live, "update-index", "--skip-worktree", "skills/senior-harness/SKILL.md")
    _modify(live, home)


def _broken(live: Path, home: Path) -> None:
    (live / ".git" / "HEAD").unlink()


@pytest.mark.parametrize(
    "unsafe",
    [_modify, _stage, _untracked, _elsewhere, _ignored, _assume_unchanged, _skip_worktree, _broken],
)
@pytest.mark.parametrize("mode", [(), ("--dry-run",)])
def test_the_flag_never_moves_off_a_copy_with_work_git_cannot_vouch_for(
    home: Path, live: Path, unsafe, mode: tuple[str, ...]
) -> None:
    unsafe(live, home)
    before = _snapshot(home)

    result = _run(home, FLAG, *mode)

    assert result.returncode == 3, result.stdout
    assert str(live) in result.stderr
    assert _snapshot(home) == before


def test_entry_only_with_the_flag_also_refuses_a_dirty_copy(home: Path, live: Path) -> None:
    _modify(live, home)
    before = _snapshot(home)

    result = _run(home, "--entry-only", FLAG)

    assert result.returncode == 3, result.stdout
    assert _snapshot(home) == before


def test_an_inherited_git_dir_cannot_make_a_dirty_copy_look_clean(
    tmp_path: Path, home: Path, live: Path
) -> None:
    decoy = tmp_path / "decoy"
    _git(home, tmp_path, "init", "-q", str(decoy))
    _modify(live, home)
    before = _snapshot(home)

    for args in ((FLAG,), ("--entry-only", FLAG)):
        result = _run(home, *args, GIT_DIR=str(decoy / ".git"), GIT_WORK_TREE=str(decoy))
        assert result.returncode == 3, result.stdout
        assert "uncommitted" in result.stderr
    assert _snapshot(home) == before


def test_a_live_copy_outside_git_needs_the_flag_and_then_moves(tmp_path: Path, home: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    slot = home / ".codex" / "skills" / "senior-harness"
    slot.parent.mkdir(parents=True)
    slot.symlink_to(plain)

    refused = _run(home)
    assert refused.returncode == 3, refused.stdout
    assert os.readlink(slot) == str(plain)

    moved = _run(home, FLAG)
    assert moved.returncode == 0, moved.stderr
    assert os.readlink(slot) == str(REPO_ROOT / "skills" / "senior-harness")


def test_a_dead_link_and_another_spelling_of_the_same_copy_need_no_flag(tmp_path: Path, home: Path) -> None:
    alias = tmp_path / "alias"
    alias.symlink_to(REPO_ROOT)
    skills = home / ".codex" / "skills"
    skills.mkdir(parents=True)
    (skills / "senior-harness").symlink_to(alias / "skills" / "senior-harness")
    (skills / "unlazy").symlink_to(tmp_path / "gone")
    (home / ".local" / "bin").mkdir(parents=True)
    relay = home / ".local" / "bin" / "relay"
    relay.symlink_to(alias / "scripts" / "pi-ceo-harness")
    (home / ".local" / "bin" / "pi-ceo-harness").symlink_to("relay")

    result = _run(home)

    assert result.returncode == 0, result.stderr
    assert all(target.startswith(f"{REPO_ROOT}/") for target in _snapshot(home).values())
