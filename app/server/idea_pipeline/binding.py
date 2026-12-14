"""Which project a GO'd idea is filed in, and which packet fields GO owns (RA-9121).

The project is chosen by Phill at GO and stored on the packet. It is never taken
from the environment and never defaulted. Only a registry row with both Linear ids
qualifies, and never a hands-off repository (``hands_off_repos.py`` is the one owner
of that list).
"""
from __future__ import annotations

import json
from typing import Any

from ..hands_off_repos import is_hands_off
from .dispose import PipelineGateError


def eligible_projects() -> list[dict[str, str]]:
    """Registry rows a GO may bind: both Linear ids present, repo not hands-off."""
    from ..goal_ticket import _PROJECTS_JSON  # noqa: PLC0415 — keeps goal_ticket off import

    registry = json.loads(_PROJECTS_JSON.read_text(encoding="utf-8"))
    rows: list[dict[str, str]] = []
    for row in registry.get("projects", []):
        repo = str(row.get("repo") or "")
        if (row.get("id") and repo and row.get("linear_project_id") and row.get("linear_team_id")
                and not is_hands_off(repo) and not is_hands_off(str(row["id"]))):
            rows.append({
                "id": str(row["id"]), "repo": repo,
                "linear_project_id": str(row["linear_project_id"]),
                "linear_team_id": str(row["linear_team_id"]),
            })
    return rows


def resolve_project(key: str) -> dict[str, str]:
    key = (key or "").strip()
    if not key:
        raise PipelineGateError("Choose the project this idea is for before GO.")
    for row in eligible_projects():
        if row["id"] == key:
            return row
    raise PipelineGateError(
        f"Project '{key}' cannot take build jobs: it is not registered with Linear ids, or it is hands-off."
    )


def is_held(packet: dict[str, Any] | None) -> bool:
    """True once GO is recorded, a Linear filing has begun, or the idea is old-code.

    The one rule every automatic writer obeys: a held packet is never rebuilt by
    intake, re-decided, or matched to a plan ticket by its words. Its verdict, GO time,
    project, reserved Linear id, ticket and old filing evidence stay as they are.
    """
    if not packet:
        return False
    return bool(packet.get("go_at") or packet.get("linear_issue_uuid") or packet.get("linear_ticket")
                or packet.get("project") or is_legacy(packet))


def is_legacy(packet: dict[str, Any] | None) -> bool:
    """True for an idea approved, or filed, by the code before RA-9121.

    That code never bound a project, so GO or filing evidence without a project marks
    it. Phill's ruling (14/12/2026): such an idea is never filed automatically. It is
    listed for a hand check in Linear, because what the old code left in Linear cannot
    be proven from text. New GOs bind the project in the same write as the GO time.
    """
    if not packet or packet.get("project"):
        return False
    return bool(packet.get("go_at") or packet.get("linear_ticket") or packet.get("linear_issue_uuid")
                or packet.get("execution_requested") or packet.get("linear_ticket_error"))


def filing_started(packet: dict[str, Any]) -> bool:
    return bool(packet.get("linear_issue_uuid") or packet.get("linear_ticket"))
