"""WS2 idea pipeline: IDEAS.md → Board packet → one-word dispose → GO."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .constants import INTAKE_FILENAME, NORTH_STAR, VERDICTS
from .dispose import (
    LEGACY_REFUSAL,
    PipelineGateError,
    authorize_go,
    dispose,
    start_spec_pipeline,
    try_execute,
)
from .intake import append_idea, default_intake_path, read_ideas
from .packet import build_packet
from .binding import eligible_projects, filing_started, is_held, is_legacy, resolve_project
from .store import default_store_dir, list_packets, read_packet, save_locked, store_lock

__all__ = [
    "INTAKE_FILENAME",
    "NORTH_STAR",
    "PipelineGateError",
    "VERDICTS",
    "append_and_examine",
    "authorize_go_for",
    "daily_snapshot",
    "dispose_idea",
    "examine_intake",
    "start_spec_pipeline",
    "try_execute_idea",
]


def _paths(repo_root: Path) -> tuple[Path, Path]:
    return default_intake_path(repo_root), default_store_dir(repo_root)


def examine_intake(repo_root: Path) -> list[dict[str, Any]]:
    intake, store = _paths(repo_root)
    ideas = read_ideas(intake)
    packets: list[dict[str, Any]] = []
    with store_lock(store):
        for idea in ideas:
            existing = read_packet(store, idea.idea_id)
            if existing and existing.get("status") == "disposed":
                packets.append(existing)
                continue
            packet = existing or build_packet(idea, ideas)
            if existing is None:
                save_locked(store, packet)
            packets.append(packet)
    # Mesh plan-lane items (mesh_packet.py) have no IDEAS.md line; list them too.
    seen = {row["idea_id"] for row in packets}
    packets.extend(row for row in list_packets(store)
                   if row.get("linear_id") and row["idea_id"] not in seen)
    return packets


def append_and_examine(
    repo_root: Path, text: str, *, source: str = "phill"
) -> dict[str, Any]:
    intake, store = _paths(repo_root)
    with store_lock(store):
        idea = append_idea(intake, text, source=source)
        existing = read_packet(store, idea.idea_id)
        if is_held(existing):
            # RA-9121: the same words again never undo a GO, its project or its job.
            return existing  # type: ignore[return-value]
        packet = build_packet(idea, read_ideas(intake))
        save_locked(store, packet)
        return packet


def _require_packet(repo_root: Path, idea_id: str) -> tuple[Path, dict[str, Any]]:
    store = default_store_dir(repo_root)
    packet = read_packet(store, idea_id)
    if packet is None:
        raise PipelineGateError("No Board packet for that idea.")
    return store, packet


def dispose_idea(repo_root: Path, idea_id: str, word: str) -> dict[str, Any]:
    with store_lock(default_store_dir(repo_root)):
        store, packet = _require_packet(repo_root, idea_id)
        updated = dispose(packet, word)
        save_locked(store, updated)
        return updated


def authorize_go_for(repo_root: Path, idea_id: str, project: str) -> dict[str, Any]:
    """GO, bound to the registry project Phill chose (RA-9121)."""
    row = resolve_project(project)
    with store_lock(default_store_dir(repo_root)):
        store, packet = _require_packet(repo_root, idea_id)
        updated = authorize_go(packet, row)
        if updated != packet:
            save_locked(store, updated)
        return updated


def try_execute_idea(repo_root: Path, idea_id: str, *, gql: Any = None) -> dict[str, Any]:
    """Record execute, then file exactly one Ready + pi-dev:autonomous ticket (W1b, RA-9121).

    Idempotent: a packet that already carries ``linear_ticket`` files nothing new. The
    reserved Linear id is saved before any request, so a retry after a lost reply asks
    for that same id instead of creating again. Every outcome is saved on the packet as
    ``filing`` and a failure is raised, so it is never silent.
    """
    from .go_ticket import file_go_ticket  # noqa: PLC0415 — keeps goal_ticket off import

    with store_lock(default_store_dir(repo_root)):
        return _execute_locked(repo_root, idea_id, file_go_ticket, gql)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_REASONS = {
    "go_project_missing": "no project is bound to this GO. Choose the project and press GO again",
    "filed_in_other_project": "this idea was already filed as {identifier} in another project. Check that job in Linear",
    "ready_state_missing": "the project's Linear team has no 'Ready for Pi-Dev' status",
    "autonomy_label_missing": "the project's Linear team has no 'pi-dev:autonomous' label",
    "team_lookup_failed": "Linear did not return the project's team settings. Retry shortly",
    "linear_not_configured": "Linear is not configured on this server (no access key). Nothing was sent",
    "linear_unreachable": "Linear could not be reached. Retry checks for the job before sending anything",
    "linear_rejected": "Linear refused the job. Retry checks for it by its reserved id before sending again",
    "create_unconfirmed": "Linear answered without the job's details. Retry checks for it by its reserved id",
    "lookup_failed": "Linear gave an unreadable answer about the reserved job. Retry checks again",
}


def _execute_locked(repo_root: Path, idea_id: str, file_go_ticket: Any, gql: Any) -> dict[str, Any]:
    store, packet = _require_packet(repo_root, idea_id)
    updated = try_execute(packet)
    if is_legacy(packet):
        # Never filed or linked automatically (Phill's ruling, 14/12/2026); nothing is
        # sent to Linear. A ticket the old code saved is named, never vouched for.
        old = (packet.get("linear_ticket") or {}).get("identifier")
        reason = LEGACY_REFUSAL + (f" The old code recorded {old}." if old else "")
        save_locked(store, dict(packet, filing={"state": "refused", "reason": reason, "at": _now()}))
        raise PipelineGateError(reason)
    if updated.get("linear_ticket"):
        save_locked(store, updated)
        return updated
    if not (updated.get("project") or {}).get("id"):
        # Saved without execution_requested: no request left, so the idea may still bind once.
        refused = dict(packet, filing={"state": "refused", "reason": _REASONS["go_project_missing"], "at": _now()})
        save_locked(store, refused)
        raise PipelineGateError(f"GO recorded, but no job was filed: {_REASONS['go_project_missing']}.")
    # The filer saves the reserved id, and "unconfirmed", before any request that could create.
    ticket = file_go_ticket(updated, gql=gql, save=lambda row: save_locked(store, row))
    if ticket.get("error"):
        code = str(ticket["error"])
        unconfirmed = bool(ticket.get("unconfirmed")) or code == "linear_unreachable"
        reason = _REASONS.get(code, "").format(identifier=ticket.get("identifier") or "another job") or (
            "Linear did not confirm the job. It may exist already; retry checks for it by its reserved id"
            if unconfirmed else f"Linear refused the job ({code})"
        )
        updated["linear_ticket_error"] = code
        updated["filing"] = {"state": "unconfirmed" if unconfirmed else "refused", "reason": reason, "at": _now()}
        save_locked(store, updated)
        label = "Filing unconfirmed" if unconfirmed else "No job filed"
        raise PipelineGateError(f"GO recorded for {updated['project']['id']}. {label}: {reason}.")
    updated.pop("linear_ticket_error", None)
    updated["linear_ticket"] = {k: ticket.get(k) for k in ("id", "identifier", "url", "state")}
    updated["filing"] = {"state": "filed", "reason": "", "at": _now()}
    save_locked(store, updated)
    return updated


def _unfiled(store: Path) -> list[dict[str, Any]]:
    """GO'd ideas with no ticket yet, read from the packet store itself (RA-9121).

    Not from IDEAS.md: a re-parse can give an idea a different id, and a GO that is
    waiting to be filed must never drop off the screen.
    """
    rows = []
    for row in list_packets(store):
        # Old-code ideas stay listed even with a ticket: that ticket is unproven (RA-9121 ruling).
        legacy = is_legacy(row)
        if legacy or (row.get("verdict") == "PROMOTE" and row.get("go_at") and not row.get("linear_ticket")):
            rows.append({
                "idea_id": row["idea_id"], "text": row.get("text", ""), "go_at": row.get("go_at"),
                "project": row.get("project") or None,
                "filing": row.get("filing") or {"state": "not_started", "reason": "", "at": None},
                "filing_started": filing_started(row),
                "legacy_blocked": legacy,
                "legacy_ticket": (row.get("linear_ticket") or {}).get("identifier") if legacy else None,
            })
    return rows


def _awaiting(packets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in packets if row.get("status") == "awaiting_dispose"]


def _pending_go(packets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in packets
        if row.get("verdict") == "PROMOTE" and not row.get("go_at") and not is_legacy(row)
    ]


def daily_snapshot(repo_root: Path) -> dict[str, Any]:
    packets = examine_intake(repo_root)
    waiting = _awaiting(packets)
    pending_go = _pending_go(packets)
    current = waiting[0] if waiting else (pending_go[0] if pending_go else None)
    return {
        "intake": INTAKE_FILENAME,
        "north_star": NORTH_STAR,
        "awaiting": len(waiting),
        "packet": current,
        "verdicts": sorted(VERDICTS),
        "go_required": True,
        "executed": False,
        "unfiled": _unfiled(default_store_dir(repo_root)),
        "projects": [{"id": row["id"], "repo": row["repo"]} for row in eligible_projects()],
    }
