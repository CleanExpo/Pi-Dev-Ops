"""Installer rollback and vendored-script contract checks."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from _launcher_python_shims import write_python_shims


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = REPO_ROOT / "skills"
VENDORED_SKILLS = ("senior-harness", "model-router", "unlazy")
INSTALLER = SKILL_ROOT / "senior-harness" / "scripts" / "install_senior_harness.sh"
RUNNER = SKILL_ROOT / "senior-harness" / "scripts" / "run_setup_driver.sh"
BOOTSTRAP = SKILL_ROOT / "senior-harness" / "scripts" / "setup_hook_bootstrap.py"


def _run_installer(home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(INSTALLER)],
        env={**os.environ, "HOME": str(home)},
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_installer_rolls_back_every_link_when_a_later_root_fails(tmp_path: Path) -> None:
    home = tmp_path / "home"
    blocked = home / ".agents" / "skills"
    blocked.mkdir(parents=True)
    blocked.chmod(0o500)
    try:
        result = _run_installer(home)
        assert result.returncode != 0, result.stdout
        assert "previous skill links were restored" in result.stderr
        for host in (".codex", ".claude"):
            for skill in VENDORED_SKILLS:
                assert not (home / host / "skills" / skill).exists()
    finally:
        blocked.chmod(0o700)


def _instructed_executables() -> set[tuple[str, str]]:
    pattern = re.compile(r"[~$\w./-]*scripts/[\w.-]+\.(?:py|sh|mjs|js)")
    found: set[tuple[str, str]] = set()
    for skill in VENDORED_SKILLS:
        for document in sorted((SKILL_ROOT / skill).rglob("*.md")):
            for token in pattern.findall(document.read_text(encoding="utf-8")):
                found.add((skill, token))
    return found


def _resolve_instruction(skill: str, token: str) -> Path:
    relative = token
    for prefix in ("~/.codex/skills/", "~/.claude/skills/", "~/.agents/skills/"):
        if relative.startswith(prefix):
            relative = "skills/" + relative[len(prefix) :]
            break
    return SKILL_ROOT / skill / relative if relative.startswith("scripts/") else REPO_ROOT / relative


def test_every_script_the_vendored_skills_instruct_is_present() -> None:
    instructed = _instructed_executables()
    assert instructed, "expected the vendored skills to instruct at least one script"
    missing = [
        f"{skill}: {token} -> {_resolve_instruction(skill, token)}"
        for skill, token in sorted(instructed)
        if not _resolve_instruction(skill, token).is_file()
    ]
    assert not missing, "vendored skills instruct scripts that do not exist: " + "; ".join(missing)


def test_vendored_unlazy_skill_claims_no_runner_it_does_not_ship() -> None:
    text = (SKILL_ROOT / "unlazy" / "SKILL.md").read_text(encoding="utf-8")
    schema = (SKILL_ROOT / "unlazy" / "references" / "plan-contract-schema.md").read_text(
        encoding="utf-8"
    )
    for document in (text, schema):
        assert "python scripts/unlazy_plan.py" not in document
        assert "node scripts/unlazy-gate-check.mjs" not in document
    assert "ships **no** plan linter" in text or "no** plan linter" in text


def _run_hook_without_python(tmp_path: Path, event: str) -> subprocess.CompletedProcess[str]:
    scripts = tmp_path / "skill" / "scripts"
    scripts.mkdir(parents=True)
    runner = scripts / RUNNER.name
    runner.write_bytes(RUNNER.read_bytes())
    fake_bin = tmp_path / "bin"
    write_python_shims(fake_bin)
    return subprocess.run(
        ["bash", str(runner), "hook", "--event", event],
        env={"PATH": f"{fake_bin}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )


def test_tool_hook_fails_closed_without_a_compatible_python(tmp_path: Path) -> None:
    result = _run_hook_without_python(tmp_path, "PreToolUse")
    assert result.returncode == 2
    assert "Senior Harness denied execution" in result.stderr


@pytest.mark.parametrize("event", ["UserPromptSubmit", "SessionStart"])
def test_prompt_hook_warns_without_blocking_when_python_is_missing(
    tmp_path: Path, event: str
) -> None:
    # RA-9085: a broken harness must not lock the founder out of typing.
    # Exit 1 is Claude Code's non-blocking error; PreToolUse above stays at 2.
    result = _run_hook_without_python(tmp_path, event)
    assert result.returncode == 1
    assert "Senior Harness denied execution" in result.stderr
    assert "tool use stays blocked" in result.stderr


def test_explicit_start_fails_when_python_is_unavailable(tmp_path: Path) -> None:
    scripts = tmp_path / "skill" / "scripts"
    scripts.mkdir(parents=True)
    runner = scripts / RUNNER.name
    runner.write_bytes(RUNNER.read_bytes())
    fake_bin = tmp_path / "bin"
    write_python_shims(fake_bin)
    result = subprocess.run(
        ["bash", str(runner), "start", "objective"],
        env={"PATH": f"{fake_bin}:/usr/bin:/bin"}, capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "Python 3.10 or newer is unavailable" in result.stderr


def test_non_python_override_cannot_silently_bypass_a_hook(tmp_path: Path) -> None:
    scripts = tmp_path / "skill" / "scripts"
    scripts.mkdir(parents=True)
    runner = scripts / RUNNER.name
    runner.write_bytes(RUNNER.read_bytes())
    fake_bin = tmp_path / "bin"
    write_python_shims(fake_bin)
    result = subprocess.run(
        ["bash", str(runner), "hook", "--event", "PreToolUse"],
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "SENIOR_HARNESS_PYTHON": "/usr/bin/true",
        }, capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "Python 3.10 or newer is unavailable" in result.stderr


@pytest.mark.parametrize(
    ("event", "expected_exit", "expected_text"),
    [
        ("PreToolUse", 2, "failed closed"),
        ("UserPromptSubmit", 1, "Prompt allowed"),
        ("SessionStart", 1, "Prompt allowed"),
    ],
)
@pytest.mark.parametrize("failure", ["missing", "crash", "timeout", "import"])
def test_hook_bootstrap_runtime_failures_block_tools_and_warn_on_prompts(
    tmp_path: Path, failure: str, event: str, expected_exit: int, expected_text: str
) -> None:
    scripts = tmp_path / "skill" / "scripts"
    scripts.mkdir(parents=True)
    runner = scripts / RUNNER.name
    runner.write_bytes(RUNNER.read_bytes())
    bootstrap = scripts / BOOTSTRAP.name
    bootstrap_text = BOOTSTRAP.read_text(encoding="utf-8")
    if failure == "timeout":
        bootstrap_text = bootstrap_text.replace("TIMEOUT_SECONDS = 30", "TIMEOUT_SECONDS = 1")
    bootstrap.write_text(bootstrap_text, encoding="utf-8")
    driver = scripts / "setup_driver.py"
    if failure == "crash":
        driver.write_text("raise RuntimeError('crash')\n", encoding="utf-8")
    elif failure == "timeout":
        driver.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    elif failure == "import":
        driver.write_text("import senior_harness_no_such_module\n", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(runner), "hook", "--event", event],
        env={**os.environ, "SENIOR_HARNESS_PYTHON": os.sys.executable},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == expected_exit
    assert expected_text in result.stderr


def test_bootstrap_keeps_a_deliberate_denial_blocking_on_prompt_events(tmp_path: Path) -> None:
    scripts = tmp_path / "skill" / "scripts"
    scripts.mkdir(parents=True)
    runner = scripts / RUNNER.name
    runner.write_bytes(RUNNER.read_bytes())
    (scripts / BOOTSTRAP.name).write_bytes(BOOTSTRAP.read_bytes())
    (scripts / "setup_driver.py").write_text("raise SystemExit(2)\n", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(runner), "hook", "--event", "UserPromptSubmit"],
        env={**os.environ, "SENIOR_HARNESS_PYTHON": os.sys.executable},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
    assert "driver failed closed" in result.stderr
