"""One-word dispose and the GO gate. Nothing starts unless GO is explicit."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .constants import VERDICTS


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PipelineGateError(ValueError):
    """Founder-facing refusal — dispose or GO was illegal."""


def normalize_verdict(word: str) -> str:
    verdict = (word or "").strip().upper()
    if verdict not in VERDICTS:
        raise PipelineGateError(
            "Dispose with one word: PROMOTE, BACKLOG, PARK, or KILL."
        )
    return verdict


def dispose(packet: dict[str, Any], word: str) -> dict[str, Any]:
    if packet.get("executed"):
        raise PipelineGateError("This idea already executed. It cannot be re-disposed.")
    from .binding import is_held  # binding imports this module

    if packet.get("linear_issue_uuid") or packet.get("linear_ticket"):
        ticket = (packet.get("linear_ticket") or {}).get("identifier") or "a reserved Linear job"
        raise PipelineGateError(
            f"This idea was already sent to Linear ({ticket}). Change or close the job there."
        )
    # RA-9121: one freeze rule. Once GO is on record (or an old attempt ran), only
    # filing changes the packet, so a stale decision from another screen cannot undo it.
    if is_held(packet) or packet.get("execution_requested") or packet.get("linear_ticket_error"):
        raise PipelineGateError(
            "GO is already on record for this idea. It cannot be re-decided here; "
            "if it should not run, close its job in Linear once filed."
        )
    verdict = normalize_verdict(word)
    updated = dict(packet)
    updated["verdict"] = verdict
    updated["status"] = "disposed"
    updated["disposed_at"] = _iso_now()
    updated["executed"] = False
    if verdict != "PROMOTE":
        updated["go_at"] = None
        updated["project"] = None  # RA-9121: the binding goes with the GO it belongs to
        updated["execution_requested"] = False
    return updated


def authorize_go(packet: dict[str, Any], project: dict[str, str]) -> dict[str, Any]:
    """Record GO bound to one project (RA-9121). The binding is one-way.

    Same project again: nothing changes. Another project once bound: refused.
    A legacy GO (made before projects were bound) may bind once, unless it already
    has a ticket or ever tried to file one: that filing may exist in Linear under the
    old default project, so it is never filed a second time automatically.
    """
    if packet.get("verdict") != "PROMOTE":
        raise PipelineGateError("GO is only allowed after PROMOTE.")
    bound = packet.get("project") or None
    if bound:
        if bound.get("id") == project["id"]:
            return dict(packet)
        raise PipelineGateError(
            f"This idea is already bound to {bound.get('id')}. It cannot move to {project['id']}."
        )
    if packet.get("linear_ticket"):
        ticket = (packet.get("linear_ticket") or {}).get("identifier") or "a ticket"
        raise PipelineGateError(
            f"Filed before projects were bound, as {ticket}. Check that job in Linear; nothing new is filed."
        )
    if packet.get("linear_issue_uuid") or packet.get("execution_requested") or packet.get("linear_ticket_error"):
        raise PipelineGateError(
            "An earlier filing attempt may already be in Linear under the old default project. "
            "Check Linear by hand; nothing new is filed."
        )
    updated = dict(packet)
    updated["project"] = dict(project)
    updated["go_at"] = packet.get("go_at") or _iso_now()
    updated["executed"] = False
    return updated


def try_execute(packet: dict[str, Any]) -> dict[str, Any]:
    """Record an execute request. Refuses without GO.

    Starts no build itself; ``try_execute_idea`` then files the one Ready +
    pi-dev:autonomous ticket the executors pick up (W1b).
    """
    if not packet.get("go_at"):
        raise PipelineGateError("Nothing executes without GO.")
    if packet.get("verdict") != "PROMOTE":
        raise PipelineGateError("Only a PROMOTE idea can execute, and only after GO.")
    updated = dict(packet)
    updated["execution_requested"] = True
    updated["executed"] = False
    return updated


def start_spec_pipeline(_packet: dict[str, Any]) -> dict[str, Any]:
    """Intentionally unused. Auto-start is out of scope for UNI-2633."""
    raise PipelineGateError("The idea pipeline does not auto-start a build.")
