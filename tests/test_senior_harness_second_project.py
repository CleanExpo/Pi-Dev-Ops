"""A session admitted in more than one project must not relock after a clear.

The launch-root record names only the first project a session was admitted in,
and a clear removes it while a receipt in a second project survives. The next
prompt from outside Git then froze as pending and collided with that receipt:
the RA-8298 lockout by another route (found by replay on 28/11/2026, before
review round 5). Whether a session is admitted is now read from its receipts.
"""

from __future__ import annotations

import json

import pytest

from tests._senior_harness_setup_support import (
    Path,
    REPO_ROOT,
    _init_repo,
    _tamper_env,
)
from tests.test_senior_harness_clear_ownership import _hook_on
from tests.test_senior_harness_pending_after_admission import (
    OBJECTIVE,
    _pending_records,
    _prompt,
    _session_start,
)

SECOND_OBJECTIVE = "Second project objective"


@pytest.fixture(autouse=True)
def _home_with_this_checkouts_skills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every hook call a temp home that has this checkout's skills installed.

    The second project carries no skills of its own, so a prompt there resolves
    senior-harness from the home skill folders. With the developer's real home
    these tests passed only where the skill happened to be installed and failed
    on GitHub (CI mirror, 29/11/2026). `_tamper_env` copies os.environ, so the
    hook subprocess sees this home.
    """
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "skills").symlink_to(REPO_ROOT / "skills", target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))


def _denied(reply: dict) -> bool:
    return reply.get("permissionDecision") == "deny" or reply.get("decision") == "block"


def _outside(tmp_path: Path) -> Path:
    outside = tmp_path / "not-git"
    outside.mkdir()
    return outside


def _drop_launch_record(tmp_path: Path) -> None:
    records = list((tmp_path / "state" / "launch-root").glob("*.json"))
    assert len(records) == 1, records
    records[0].unlink()


@pytest.mark.parametrize("clear_from", ["first-project", "outside-git"])
def test_clear_elsewhere_does_not_relock_the_second_project(
    tmp_path: Path, clear_from: str
) -> None:
    env = _tamper_env(tmp_path)
    session = f"two-projects-{clear_from}"
    second = tmp_path / "second-project"
    _init_repo(second)
    outside = _outside(tmp_path)
    for cwd, objective in ((REPO_ROOT, OBJECTIVE), (second, SECOND_OBJECTIVE)):
        admitted = _prompt(session, cwd, objective, env)
        assert "froze the primary objective" in admitted["additionalContext"]

    cleared_from = REPO_ROOT if clear_from == "first-project" else outside
    _session_start(session, cleared_from, env, "clear")
    note = _prompt(session, outside, "A note from outside Git", env)
    assert not _denied(note), note
    assert _pending_records(tmp_path) == [], "an admitted session froze a pending objective"

    back = _prompt(session, second, "Back in the second project", env)
    assert not _denied(back), back
    assert SECOND_OBJECTIVE in back["additionalContext"]


def test_clear_in_one_project_keeps_the_other_projects_objective(tmp_path: Path) -> None:
    """A clear replaces the objective of the project it is sent in, and no other.

    Codex round 5: the clear followed the launch-root record and deleted the
    first project's receipt, whichever project the clear was sent from.
    """
    env = _tamper_env(tmp_path)
    session = "two-projects-clear-second"
    second = tmp_path / "second-project"
    _init_repo(second)
    for cwd, objective in ((REPO_ROOT, OBJECTIVE), (second, SECOND_OBJECTIVE)):
        _prompt(session, cwd, objective, env)

    _session_start(session, second, env, "clear")
    back = _prompt(session, REPO_ROOT, "Back in the first project", env)
    assert not _denied(back), back
    assert OBJECTIVE in back["additionalContext"], back
    fresh = _prompt(session, second, "A new objective for the second project", env)
    assert "froze the primary objective" in fresh["additionalContext"], fresh


def test_clear_after_a_corrupt_launch_record_does_not_relock(tmp_path: Path) -> None:
    """A clear drops an unreadable launch-root record and leaves the receipt."""
    env = _tamper_env(tmp_path)
    session = "corrupt-launch-record"
    outside = _outside(tmp_path)
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    records = list((tmp_path / "state" / "launch-root").glob("*.json"))
    assert len(records) == 1, records
    records[0].write_text("{not json", encoding="utf-8")
    assert _denied(_prompt(session, outside, "hello", env)), "a corrupt record is reported"

    _session_start(session, outside, env, "clear")
    assert not records[0].exists(), "the clear left an unreadable launch-root record behind"
    assert not _denied(_prompt(session, outside, "after the clear", env))
    assert _pending_records(tmp_path) == []
    back = _prompt(session, REPO_ROOT, "Back in the project", env)
    assert not _denied(back), back
    assert OBJECTIVE in back["additionalContext"]


def test_tampered_receipt_does_not_count_as_admission(tmp_path: Path) -> None:
    """Only a receipt that verifies stops the pending freeze; an edited file changes nothing."""
    env = _tamper_env(tmp_path)
    session = "tampered-receipt"
    _prompt(session, REPO_ROOT, OBJECTIVE, env)
    _drop_launch_record(tmp_path)
    receipts = [
        p for p in (tmp_path / "state").glob("*/*.json")
        if p.parent.name not in {"launch-root", "pending-project", "session-locks"}
    ]
    assert len(receipts) == 1, receipts
    state = json.loads(receipts[0].read_text(encoding="utf-8"))
    state["receipt"]["setup_contract"]["literal_objective"] = "Edited after sealing"
    receipts[0].write_text(json.dumps(state), encoding="utf-8")

    _prompt(session, _outside(tmp_path), "First real prompt", env)
    assert len(_pending_records(tmp_path)) == 1


def test_another_surface_receipt_does_not_count_as_admission(tmp_path: Path) -> None:
    """A Codex receipt under the same session id is not a Claude admission."""
    env = _tamper_env(tmp_path)
    session = "codex-receipt-only"
    _hook_on(
        "codex", "UserPromptSubmit",
        {"session_id": session, "cwd": str(REPO_ROOT), "prompt": OBJECTIVE}, env,
    )
    _drop_launch_record(tmp_path)

    _prompt(session, _outside(tmp_path), "Claude prompt outside Git", env)
    assert len(_pending_records(tmp_path)) == 1
