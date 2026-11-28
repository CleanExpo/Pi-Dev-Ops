"""A prompt sent from outside Git after admission must not lock the session.

Before this fix, an admitted session whose cwd had moved outside Git (a persisted
`cd`, a scratchpad folder) froze its next prompt -- often a background task
notification or a one-word reply -- as a *pending* objective. The next prompt
back inside the project then found both the frozen objective and the pending
one, could not order them, and denied every prompt until `/clear`.
"""

from __future__ import annotations

from tests._senior_harness_setup_support import (
    Path,
    REPO_ROOT,
    _global_hook,
    _global_hook_result,
    _tamper_env,
)

OBJECTIVE = "Develop the Senior Harness pending-after-admission guard"


def _prompt(session: str, cwd: Path, prompt: str, env: dict[str, str]) -> dict:
    """Hook output plus the top-level `decision`, where a prompt refusal is reported.

    The hook-specific block alone never carries `decision`, so a "not blocked"
    assertion made on it could not fail.
    """
    full = _global_hook_result(
        "UserPromptSubmit",
        {"session_id": session, "cwd": str(cwd), "prompt": prompt},
        env,
    )
    return {**full["hookSpecificOutput"], "decision": full.get("decision")}


def _pending_records(tmp_path: Path) -> list[Path]:
    return list((tmp_path / "state" / "pending-project").glob("*.json"))


def test_prompt_outside_git_after_admission_does_not_lock_session(
    tmp_path: Path,
) -> None:
    env = _tamper_env(tmp_path)
    session = "pending-after-admission"
    admitted = _prompt(session, REPO_ROOT, OBJECTIVE, env)
    assert "froze the primary objective" in admitted["additionalContext"]
    outside = tmp_path / "not-git"
    outside.mkdir()

    reply = _prompt(session, outside, "Yes, attach it", env)
    assert reply.get("permissionDecision") != "deny", reply
    assert reply.get("decision") != "block", reply
    assert OBJECTIVE in reply["additionalContext"]
    assert _pending_records(tmp_path) == []

    back_home = _prompt(session, REPO_ROOT, "Open RestoreAssist", env)
    assert back_home.get("permissionDecision") != "deny", back_home
    assert back_home.get("decision") != "block", back_home
    assert OBJECTIVE in back_home["additionalContext"]


def test_never_admitted_session_outside_git_still_freezes_pending(
    tmp_path: Path,
) -> None:
    env = _tamper_env(tmp_path)
    outside = tmp_path / "not-git"
    outside.mkdir()
    first = _prompt("never-admitted-pending", outside, "Plan the work", env)
    assert "froze a pending primary objective" in first["additionalContext"]
    assert len(_pending_records(tmp_path)) == 1


def _session_start(session: str, cwd: Path, env: dict[str, str], source: str) -> dict:
    return _global_hook(
        "SessionStart", {"session_id": session, "cwd": str(cwd), "source": source}, env
    )


def test_clear_from_outside_git_keeps_the_project_objective(
    tmp_path: Path,
) -> None:
    """A clear sent from outside Git never replaces a project's primary objective.

    Codex round 5: an earlier version of this fix let that clear delete the
    project's receipt, so the next prompt in the project became a new primary
    objective, which the hook never allowed before. The receipt stays, the clear
    reply names the objective that is still frozen, and because the receipt
    answers "is this session admitted" the next outside-Git prompt is
    subordinate and freezes nothing, so the lockout does not come back either.
    """
    env = _tamper_env(tmp_path)
    session = "clear-outside-git"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    outside = tmp_path / "not-git"
    outside.mkdir()
    cleared = _session_start(session, outside, env, "clear")
    assert OBJECTIVE in cleared["additionalContext"], cleared

    note = _prompt(session, outside, "Replacement objective", env)
    assert note.get("decision") != "block", note
    assert _pending_records(tmp_path) == []
    back_home = _prompt(session, REPO_ROOT, "Continue the work", env)
    assert back_home.get("decision") != "block", back_home
    assert back_home.get("permissionDecision") != "deny", back_home
    assert OBJECTIVE in back_home["additionalContext"]
    assert "Replacement objective" not in back_home["additionalContext"]


def test_unsealed_receipt_at_launch_root_is_not_trusted(tmp_path: Path) -> None:
    """The outside-Git path must validate the receipt as the in-repo path does."""
    import json

    env = _tamper_env(tmp_path)
    session = "forged-launch-receipt"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    receipts = [
        p for p in (tmp_path / "state").rglob("*.json")
        if "pending-project" not in p.parts and "launch-root" not in p.parts
        and OBJECTIVE in p.read_text(encoding="utf-8")
    ]
    assert len(receipts) == 1, receipts
    receipts[0].write_text(
        json.dumps({"receipt": {"setup_contract": {"literal_objective": "Forged text"}}}),
        encoding="utf-8",
    )
    outside = tmp_path / "not-git"
    outside.mkdir()

    reply = _prompt(session, outside, "Yes, attach it", env)
    assert "Forged text" not in reply.get("additionalContext", ""), reply
    assert "Senior Harness denied the prompt" in reply["additionalContext"], reply
