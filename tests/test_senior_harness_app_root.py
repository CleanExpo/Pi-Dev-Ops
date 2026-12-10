"""run_setup_driver.sh must find the checkout that holds `app` (RA-9085).

The driver imports `app.server.task_routing`. A symlinked install reaches the
checkout through the launcher's `cd -P`; a plain copy of the skill (for example
under ~/.claude/skills, or a plugin's skills-library) does not, and every
lifecycle hook then died with ModuleNotFoundError: No module named 'app',
blocking every prompt on the founder's Mac on 2026-12-11.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER = REPO_ROOT / "skills" / "senior-harness" / "scripts" / "run_setup_driver.sh"
PROBE = (
    "import importlib.util\n"
    "try:\n"
    "    found = importlib.util.find_spec('app.server.task_routing') is not None\n"
    "except ModuleNotFoundError:\n"
    "    found = False\n"
    "print('APP_FOUND' if found else 'APP_MISSING')\n"
)


def _copied_skill(tmp_path: Path) -> Path:
    """A plain copy of the launcher with nothing named `app` above it."""
    scripts = tmp_path / "installed" / "skills" / "senior-harness" / "scripts"
    scripts.mkdir(parents=True)
    runner = scripts / RUNNER.name
    runner.write_bytes(RUNNER.read_bytes())
    (scripts / "setup_driver.py").write_text(PROBE, encoding="utf-8")
    return runner


def _run(runner: Path, home: Path, extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "SENIOR_HARNESS_PYTHON": os.sys.executable,
        **extra,
    }
    return subprocess.run(
        ["sh", str(runner), "status"], env=env, capture_output=True, text=True, timeout=30
    )


def test_copied_install_finds_app_through_the_canonical_checkout(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "Pi-Dev-Ops").symlink_to(REPO_ROOT)
    result = _run(_copied_skill(tmp_path), home, {})
    assert result.returncode == 0, result.stderr
    assert "APP_FOUND" in result.stdout


def test_explicit_repo_setting_wins_over_home_lookup(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    result = _run(_copied_skill(tmp_path), home, {"SENIOR_HARNESS_REPO": str(REPO_ROOT)})
    assert "APP_FOUND" in result.stdout


def test_positive_control_copy_without_any_checkout_cannot_import_app(tmp_path: Path) -> None:
    # Proves the two tests above measure the lookup, not an ambient PYTHONPATH.
    home = tmp_path / "home"
    home.mkdir()
    result = _run(_copied_skill(tmp_path), home, {"PYTHONPATH": ""})
    assert "APP_MISSING" in result.stdout


def test_installed_copy_finds_app_through_the_source_in_its_marker(tmp_path: Path) -> None:
    # RA-9087: the installer marks Claude's copy with its source checkout, which may be the
    # live checkout on another drive rather than ~/Pi-Dev-Ops.
    runner = _copied_skill(tmp_path)
    skill = runner.parent.parent
    source = REPO_ROOT / "skills" / "senior-harness"
    (skill / ".pi-dev-ops-installed-copy").write_text(f"source={source}\ncommit=x\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    result = _run(runner, home, {"PYTHONPATH": ""})
    assert "APP_FOUND" in result.stdout
