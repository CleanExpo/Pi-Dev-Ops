"""Live-sync with Claude's slots as local copies of the live checkout (RA-9087).

The claude-stable startup check refuses a link from ~/.claude/skills to the external SSD,
so the installer now places local copies there. Live-sync must accept a copy it can trace
to the live checkout, refresh it when it moves that checkout, and still refuse anything else.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from _live_sync_mac import Mac

MARKER = ".pi-dev-ops-installed-copy"


@pytest.fixture
def mac(tmp_path: Path):
    made = Mac(tmp_path)
    yield made
    made.links.chmod(0o755)


def _make_copy(mac: Mac, source: Path, commit: str) -> None:
    mac.skill.unlink()
    shutil.copytree(source / "skills" / "senior-harness", mac.skill)
    (mac.skill / MARKER).write_text(
        f"source={(source / 'skills' / 'senior-harness').resolve()}\ncommit={commit}\n", encoding="utf-8"
    )


def test_a_copy_of_the_live_checkout_is_synced_and_refreshed(mac: Mac) -> None:
    _make_copy(mac, mac.live, mac.old)
    new = mac.commit("second")
    driver = mac.origin / "skills" / "senior-harness" / "scripts" / "run_setup_driver.sh"
    driver.write_text(driver.read_text(encoding="utf-8") + "# second\n", encoding="utf-8")
    new = mac.commit("third")

    result = mac.run()

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.head() == new
    assert f"local copies refreshed to {new[:8]}: senior-harness" in result.stdout
    copied = mac.skill / "scripts" / "run_setup_driver.sh"
    assert not mac.skill.is_symlink()
    assert copied.read_text(encoding="utf-8").endswith("# second\n")
    assert f"commit={new}" in (mac.skill / MARKER).read_text(encoding="utf-8")
    assert not list(mac.skill.parent.glob(".senior-harness.*")), "no staging or backup left behind"


def test_a_current_copy_is_left_alone_and_nothing_is_printed(mac: Mac) -> None:
    assert mac.run().returncode == 0  # first run proves the live copy
    _make_copy(mac, mac.live, mac.head())
    before = (mac.skill / MARKER).stat().st_mtime_ns

    result = mac.run()

    assert (result.returncode, result.stdout) == (0, "")
    assert (mac.skill / MARKER).stat().st_mtime_ns == before


def test_a_copy_of_another_checkout_stops_the_sync(mac: Mac) -> None:
    _make_copy(mac, mac.origin, mac.old)
    mac.commit("second")

    result = mac.run()

    assert result.returncode == 1
    assert "sync skipped" in result.stdout
    assert f"a local copy of {(mac.origin / 'skills' / 'senior-harness').resolve()}" in result.stdout
    assert mac.head() == mac.old


def test_a_failed_move_leaves_the_copy_untouched(mac: Mac) -> None:
    _make_copy(mac, mac.live, mac.old)
    (mac.origin / "dies").write_text("", encoding="utf-8")
    mac.commit("second")
    before = (mac.skill / MARKER).read_text(encoding="utf-8")

    result = mac.run()

    assert result.returncode == 1
    assert mac.head() == mac.old
    assert (mac.skill / MARKER).read_text(encoding="utf-8") == before
