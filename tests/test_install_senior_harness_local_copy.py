"""Claude's senior-harness slot is a real local copy, not a link (RA-9087).

The claude-stable startup check refuses to launch Claude unless
~/.claude/skills/senior-harness is a local directory, so an unmounted external drive
can never take the safeguard away. The installer used to link every slot, which made
Claude refuse to start on the founder's Mac on 2026-12-11. These tests pin the copy
slot: it is installed, refreshed, never overwrites someone else's folder, and rolls
back when a later step fails.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = REPO_ROOT / "skills" / "senior-harness" / "scripts" / "install_senior_harness.sh"
SOURCE = REPO_ROOT / "skills" / "senior-harness"
MARKER = ".pi-dev-ops-installed-copy"


def _run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(INSTALLER), *args],
        env=dict(os.environ, HOME=str(home)), capture_output=True, text=True, check=False,
    )


def _slot(home: Path) -> Path:
    return home / ".claude" / "skills" / "senior-harness"


def test_fresh_install_places_a_marked_copy_and_links_the_rest(tmp_path: Path) -> None:
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    slot = _slot(tmp_path)
    assert slot.is_dir() and not slot.is_symlink()
    assert f"source={SOURCE}" in (slot / MARKER).read_text(encoding="utf-8")
    assert (slot / "SKILL.md").read_bytes() == (SOURCE / "SKILL.md").read_bytes()
    for skill in ("model-router", "unlazy"):
        other = tmp_path / ".claude" / "skills" / skill
        assert other.is_dir() and not other.is_symlink() and (other / MARKER).is_file()
    assert (tmp_path / ".codex" / "skills" / "senior-harness").is_symlink()
    assert not list(slot.parent.glob("*.installing.*")), "no staging left behind"
    assert not list(slot.parent.glob("*.previous.*")), "no backup left behind"


def test_rerun_refreshes_a_copy_this_installer_made(tmp_path: Path) -> None:
    assert _run(tmp_path).returncode == 0
    stale = _slot(tmp_path) / "SKILL.md"
    stale.write_text("stale\n", encoding="utf-8")
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert stale.read_bytes() == (SOURCE / "SKILL.md").read_bytes()


def test_an_unmarked_copy_identical_to_the_source_is_adopted(tmp_path: Path) -> None:
    # The state the founder's Mac is in after the 2026-12-11 manual repair.
    slot = _slot(tmp_path)
    slot.parent.mkdir(parents=True)
    subprocess.run(["cp", "-R", str(SOURCE), str(slot)], check=True)
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert (slot / MARKER).is_file()


def test_a_foreign_folder_is_never_overwritten(tmp_path: Path) -> None:
    slot = _slot(tmp_path)
    slot.mkdir(parents=True)
    (slot / "SKILL.md").write_text("someone else's work\n", encoding="utf-8")
    result = _run(tmp_path)
    assert result.returncode == 3
    assert "refusing to replace real path" in result.stderr
    assert (slot / "SKILL.md").read_text(encoding="utf-8") == "someone else's work\n"
    assert not (tmp_path / ".codex" / "skills" / "senior-harness").exists()


def test_an_up_to_date_copy_is_reported_current(tmp_path: Path) -> None:
    assert _run(tmp_path).returncode == 0
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"CURRENT {_slot(tmp_path)}" in result.stdout
    assert "COPY    " not in result.stdout


def test_dry_run_changes_nothing(tmp_path: Path) -> None:
    result = _run(tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "COPY    " in result.stdout
    assert not _slot(tmp_path).exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_later_failure_restores_the_previous_copy(tmp_path: Path) -> None:
    assert _run(tmp_path).returncode == 0
    marker = _slot(tmp_path) / MARKER
    before = marker.read_text(encoding="utf-8")
    (_slot(tmp_path) / "SKILL.md").write_text("previous\n", encoding="utf-8")
    blocked = tmp_path / ".agents" / "skills"
    for skill in ("senior-harness", "model-router", "unlazy"):
        (blocked / skill).unlink()
    blocked.chmod(0o500)
    try:
        result = _run(tmp_path)
        assert result.returncode != 0
        assert (_slot(tmp_path) / "SKILL.md").read_text(encoding="utf-8") == "previous\n"
        assert marker.read_text(encoding="utf-8") == before
        assert not list(_slot(tmp_path).parent.glob("*.installing.*"))
        assert not list(_slot(tmp_path).parent.glob("*.previous.*"))
    finally:
        blocked.chmod(0o700)
