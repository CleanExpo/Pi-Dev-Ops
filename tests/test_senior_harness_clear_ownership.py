"""A clear only deletes session records its own host surface owns.

Split from test_senior_harness_pending_after_admission.py for the 300-line
ceiling. Each test here pins one review finding on RA-8298 (Codex rounds 1-4).
"""

from __future__ import annotations

import pytest

from tests._senior_harness_setup_support import (
    Path,
    REPO_ROOT,
    _tamper_env,
)
from tests.test_senior_harness_pending_after_admission import (
    OBJECTIVE,
    _pending_records,
    _prompt,
    _session_start,
)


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



@pytest.mark.parametrize("where", ["outside-git", "in-repo"])
def test_launch_root_clear_keeps_a_receipt_owned_by_another_surface(
    tmp_path: Path, where: str
) -> None:
    """Codex round 4: clear_launch_root unlinked the receipt itself, skipping ownership.

    A sealed codex receipt sitting in a claude session's receipt slot must survive
    that claude session's clear, from inside the repository or outside Git.
    """
    import shutil

    env = _tamper_env(tmp_path)
    _prompt("claude-x", REPO_ROOT, OBJECTIVE, env)
    _hook_on("codex", "UserPromptSubmit",
             {"session_id": "codex-y", "cwd": str(REPO_ROOT), "prompt": "Codex objective"}, env)
    (claude_slot,) = _receipt_files(tmp_path, OBJECTIVE)
    (codex_receipt,) = _receipt_files(tmp_path, "Codex objective")
    shutil.copyfile(codex_receipt, claude_slot)
    cwd = REPO_ROOT
    if where == "outside-git":
        cwd = tmp_path / "not-git"
        cwd.mkdir()
    _session_start("claude-x", cwd, env, "clear")
    assert claude_slot.is_file(), "a claude clear deleted a receipt sealed for codex"
    assert codex_receipt.is_file()


# Every unlink in the hook scripts, by (file, receiver). Exact strings, no patterns.
# Session receipts and pending records may only be deleted by
# setup_ownership.discard_unless_owned_elsewhere; the other two are a temp file
# and the launch-root record, which carries its own seal and surface check.
_ALLOWED_UNLINKS = {
    ("setup_ownership.py", "path"),
    ("setup_state.py", "temporary"),
    ("setup_launch.py", "path"),
}


def test_only_the_ownership_function_deletes_session_records() -> None:
    """Rounds 1, 2 and 4 each found a clear that unlinked a record on its own."""
    import ast

    from tests._senior_harness_setup_support import SCRIPT_DIR

    found = set()
    # The hook layer is the setup_* scripts; grill_* and senior_harness_* keep
    # their own files and never touch receipts or pending records.
    for source in sorted(SCRIPT_DIR.glob("setup_*.py")):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"unlink", "remove", "rmtree"}):
                receiver = ast.unparse(node.func.value)
                found.add((source.name, receiver))
    assert found, "the scan found no unlink at all, so it is not reading the scripts"
    assert found <= _ALLOWED_UNLINKS, sorted(found - _ALLOWED_UNLINKS)
