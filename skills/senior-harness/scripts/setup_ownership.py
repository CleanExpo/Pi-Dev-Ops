"""Which sealed record governs a session, and which host surface owns it.

Split from setup_state so that module stays under the 300-line ceiling. Both
helpers read records only under a verified seal: an unsealed or forged record
never governs a prompt and never shields itself from a clear.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from setup_common import SetupError, _hook_output
from setup_launch import launch_root_state
from setup_state import (
    _pending_quarantine_reason,
    _read_pending_objective,
    _read_state,
    _session_key,
    _state_root,
)
from setup_validation import _receipt_envelope_errors

# A project's receipts live in a folder named by 20 hex characters (_state_path).
_PROJECT_FOLDER = re.compile(r"[0-9a-f]{20}")


def _verified_contract(state_path: Path) -> tuple[dict[str, Any] | None, str]:
    """(setup contract, "") for a receipt that verifies and holds an objective, else (None, why)."""
    try:
        contract, errors = _receipt_envelope_errors(_read_state(state_path)["receipt"])
        primary = contract.get("literal_objective")
    except (KeyError, TypeError, AttributeError, SetupError) as exc:
        return None, f"startup receipt cannot be read: {exc}"
    if errors or not isinstance(primary, str):
        return None, "; ".join(errors) or "startup receipt has no literal objective"
    return contract, ""


def _objective_in_any_project(session_id: str, surface: str) -> str | None:
    """Objective of a verified receipt this surface holds for the session, in any project.

    The launch-root record names only the first project a session was admitted
    in, and a clear removes it while a receipt in another project survives. So
    whether a session is admitted is asked of the receipts themselves, never
    of that record alone. A receipt that fails verification, or names another
    host surface, does not count.
    """
    name = f"{_session_key(session_id)}.json"
    for state_path in sorted(_state_root().glob(f"*/{name}")):
        if not _PROJECT_FOLDER.fullmatch(state_path.parent.name):
            continue
        contract, _why = _verified_contract(state_path)
        if contract is not None and contract.get("surface") == surface:
            return contract["literal_objective"]
    return None


def _subordinate(event: str, primary: str, receipt: str) -> dict[str, Any]:
    return _hook_output(
        event,
        f"Senior Harness primary objective remains frozen byte-for-byte: {primary!r}. "
        f"This prompt was sent from outside Git and is a subordinate instruction under "
        f"{receipt}; it grants no new authority.",
    )


def _admitted_elsewhere(
    payload: dict[str, Any], *, surface: str, event: str
) -> dict[str, Any] | None:
    """An admitted session's prompt from outside Git is subordinate, never pending.

    Freezing it as a pending objective made the next in-project prompt find two
    objectives it could not order, and every prompt was denied until /clear.
    """
    session_id = payload["session_id"]
    try:
        routed = launch_root_state(session_id, surface)
    except SetupError as exc:
        return _hook_output(event, _pending_quarantine_reason(exc), deny=True)
    if routed is None:
        primary = _objective_in_any_project(session_id, surface)
        if primary is None:
            return None
        return _subordinate(event, primary, "a startup receipt this session holds in a project")
    root, state_path, _seal = routed
    contract, reason = _verified_contract(state_path)
    if contract is None:
        return _hook_output(
            event,
            f"Senior Harness denied the prompt: the launch-root receipt at {root} is invalid "
            f"({reason}). An explicit SessionStart with source=clear sent inside that project "
            f"discards it; one sent from here stops this session being routed to it.",
            deny=True,
        )
    return _subordinate(
        event, contract["literal_objective"], f"the launch-root receipt at {root}"
    )


def _owned_by_other_surface(path: Path, surface: str, session_id: str) -> bool:
    """True only when a VALID record for THIS session names a different host surface.

    Every clear path asks this before deleting a receipt or pending record, so a
    clear on one surface (Codex, Claude, Cursor) never discards another
    surface's objective for the same session id. An unreadable, unsealed,
    forged or wrong-session record yields False and stays clearable, so
    ownership can never be forged or copied into a lock that no clear can lift.

    Validity is decided by the same validators the prompt path uses (never a
    copy of them): _read_pending_objective for pending records, which binds the
    seal, the session key and the surface; _receipt_envelope_errors for receipts.
    A receipt carries no session identity, so its binding is its session-keyed
    path; that limit is tracked separately, not checked here.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(record, dict):
        return False
    claimed = record.get("surface")
    if isinstance(record.get("receipt"), dict):
        contract, errors = _receipt_envelope_errors(record["receipt"])
        claimed = None if errors else contract.get("surface")
    elif isinstance(claimed, str):
        try:
            _read_pending_objective(path, session_id=session_id, surface=claimed)
        except SetupError:
            claimed = None
    else:
        claimed = None
    return isinstance(claimed, str) and claimed != surface


def discard_unless_owned_elsewhere(path: Path, surface: str, session_id: str) -> bool:
    """The ONLY way a clear deletes a session receipt or pending record.

    Rounds 1, 2 and 4 of review each found a clear path that unlinked a record
    itself and skipped the ownership check. Routing every deletion through this
    one function, and pinning that no other call site unlinks these records
    (tests/test_senior_harness_pending_after_admission.py), removes that kind.
    """
    if _owned_by_other_surface(path, surface, session_id):
        return False
    path.unlink(missing_ok=True)
    return True
