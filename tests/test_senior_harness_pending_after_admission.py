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
    _tamper_env,
)

OBJECTIVE = "Develop the Senior Harness pending-after-admission guard"


def _prompt(session: str, cwd: Path, prompt: str, env: dict[str, str]) -> dict:
    return _global_hook(
        "UserPromptSubmit",
        {"session_id": session, "cwd": str(cwd), "prompt": prompt},
        env,
    )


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


def test_clear_from_outside_git_discards_the_launch_root_receipt(
    tmp_path: Path,
) -> None:
    """A clear sent from outside Git must not leave the old receipt to collide with.

    Before, the clear dropped the launch-root record but kept the receipt, so the
    next outside-Git prompt froze as pending and the next in-repo prompt found
    both records and denied every prompt -- today's lockout by another route.
    """
    env = _tamper_env(tmp_path)
    session = "clear-outside-git"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    outside = tmp_path / "not-git"
    outside.mkdir()
    _session_start(session, outside, env, "clear")

    _prompt(session, outside, "New objective after clear", env)
    back_home = _prompt(session, REPO_ROOT, "Continue the new objective", env)
    assert back_home.get("decision") != "block", back_home
    assert back_home.get("permissionDecision") != "deny", back_home
    assert "New objective after clear" in back_home["additionalContext"]
    assert OBJECTIVE not in back_home["additionalContext"]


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


def test_clear_on_another_surface_keeps_this_surface_receipt(tmp_path: Path) -> None:
    """A clear from a different host surface must not discard this surface's objective.

    Codex review of aabf94f72: the launch-root delete checked the seal and session
    key but not the surface, so a Codex clear wiped a Claude session's receipt.
    """
    import json
    import subprocess
    import sys

    from tests._senior_harness_setup_support import SCRIPT_DIR

    env = _tamper_env(tmp_path)
    session = "shared-session-id"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    receipts = [
        p for p in (tmp_path / "state").rglob("*.json")
        if "pending-project" not in p.parts and "launch-root" not in p.parts
        and OBJECTIVE in p.read_text(encoding="utf-8")
    ]
    assert len(receipts) == 1, receipts
    outside = tmp_path / "not-git"
    outside.mkdir()
    subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "setup_driver.py"), "hook", "--surface", "codex",
         "--event", "SessionStart", "--allow-non-git"],
        input=json.dumps({"session_id": session, "cwd": str(outside),
                          "hook_event_name": "SessionStart", "source": "clear"}),
        text=True, capture_output=True, env=env, check=False,
    )
    assert receipts[0].is_file(), "a codex clear deleted the claude receipt"


def _hook_on(surface: str, event: str, payload: dict, env: dict[str, str]) -> None:
    import json
    import subprocess
    import sys

    from tests._senior_harness_setup_support import SCRIPT_DIR

    subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "setup_driver.py"), "hook", "--surface", surface,
         "--event", event, "--allow-non-git"],
        input=json.dumps({**payload, "hook_event_name": event}),
        text=True, capture_output=True, env=env, check=False,
    )


def _receipt_files(tmp_path: Path, text: str) -> list[Path]:
    return [
        p for p in (tmp_path / "state").rglob("*.json")
        if "pending-project" not in p.parts and "launch-root" not in p.parts
        and text in p.read_text(encoding="utf-8")
    ]


def test_in_repo_clear_on_another_surface_keeps_this_surface_receipt(
    tmp_path: Path,
) -> None:
    """Codex review round 2: the in-repository clear path had the same cross-surface hole."""
    env = _tamper_env(tmp_path)
    session = "shared-session-in-repo"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    receipts = _receipt_files(tmp_path, OBJECTIVE)
    assert len(receipts) == 1, receipts
    _hook_on("codex", "SessionStart",
             {"session_id": session, "cwd": str(REPO_ROOT), "source": "clear"}, env)
    assert receipts[0].is_file(), "an in-repo codex clear deleted the claude receipt"
    again = _prompt(session, REPO_ROOT, "A later subordinate prompt", env)
    assert OBJECTIVE in again["additionalContext"]


def test_clear_on_another_surface_keeps_that_surface_pending_record(
    tmp_path: Path,
) -> None:
    """A pending record is owned by its surface too; another surface's clear leaves it."""
    env = _tamper_env(tmp_path)
    session = "shared-session-pending"
    outside = tmp_path / "not-git"
    outside.mkdir()
    _hook_on("codex", "UserPromptSubmit",
             {"session_id": session, "cwd": str(outside), "prompt": "Codex pending"}, env)
    assert len(_pending_records(tmp_path)) == 1
    for cwd in (outside, REPO_ROOT):
        _session_start(session, cwd, env, "clear")
        assert len(_pending_records(tmp_path)) == 1, f"claude clear from {cwd} removed it"


def test_forged_receipt_naming_another_surface_is_still_clearable(
    tmp_path: Path,
) -> None:
    """Ownership is read only under a valid seal, so a forged record cannot block a clear.

    The clear comes from codex while the launch record belongs to claude, so
    clear_launch_root leaves the receipt alone and only the shared ownership
    check decides (Codex round 3: the earlier version let clear_launch_root
    delete it, so the test passed even when the check always said "keep").
    """
    import json

    env = _tamper_env(tmp_path)
    session = "forged-surface-receipt"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    receipts = _receipt_files(tmp_path, OBJECTIVE)
    assert len(receipts) == 1, receipts
    state = json.loads(receipts[0].read_text(encoding="utf-8"))
    state["receipt"]["setup_contract"]["surface"] = "cursor"
    receipts[0].write_text(json.dumps(state), encoding="utf-8")
    _hook_on("codex", "SessionStart",
             {"session_id": session, "cwd": str(REPO_ROOT), "source": "clear"}, env)
    assert not receipts[0].is_file(), "a forged owner surface made the receipt unclearable"


def test_sealed_pending_record_from_another_session_is_still_clearable(
    tmp_path: Path,
) -> None:
    """A valid seal proves origin, not which session's slot the record sits in.

    Codex round 3: a codex pending record for session A, copied byte for byte to
    session B's slot, survived B's clear and denied B's next prompt.
    """
    import hashlib
    import shutil

    env = _tamper_env(tmp_path)
    outside = tmp_path / "not-git"
    outside.mkdir()
    _hook_on("codex", "UserPromptSubmit",
             {"session_id": "session-a", "cwd": str(outside), "prompt": "A pending"}, env)
    (source,) = _pending_records(tmp_path)
    target = source.with_name(hashlib.sha256(b"session-b").hexdigest() + ".json")
    shutil.copyfile(source, target)
    _session_start("session-b", outside, env, "clear")
    assert not target.is_file(), "a copied record from another session survived the clear"
    assert source.is_file(), "the clear must not touch session A's own record"
    nxt = _prompt("session-b", outside, "B objective", env)
    assert "froze a pending primary objective" in nxt["additionalContext"], nxt
