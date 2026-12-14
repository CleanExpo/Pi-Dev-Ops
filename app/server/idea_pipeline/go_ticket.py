"""GO → one Linear build ticket, in the project Phill chose (W1b; RA-9121).

``try_execute_idea`` files exactly one ticket in Ready for Pi-Dev with
``pi-dev:autonomous`` — the one signal every executor admits through
``issue_is_claimable``. It starts nothing itself: a runner or the poller picks the
ticket up like any other approved work.

The target is the project bound to the packet at GO (``packet["project"]``). There is
no environment default: a packet without a bound project files nothing.

Exactly once: before the first create the packet reserves a UUID
(``linear_issue_uuid``) and stores it. Every attempt asks Linear for that id first and
only creates when Linear says it does not exist, sending the same id. Linear refuses
a second issue with one id, so a lost response can never become two jobs. A lookup
Linear cannot answer means "unconfirmed": no create, and the reason is shown.
"""
from __future__ import annotations

from typing import Any, Callable

from ..autonomy_eligibility import AUTONOMY_LABEL, READY_STATUS_NAME
from ..goal_ticket import _linear_gql, _submit_issue

GqlFn = Callable[..., dict[str, Any]]
_TITLE_MAX = 200


def _team_ids(gql: GqlFn, team_id: str) -> tuple[str | None, str | None]:
    """(Ready for Pi-Dev state id, pi-dev:autonomous label id) on the team."""
    res = gql(
        "query($id: String!) { team(id: $id) {"
        " states { nodes { id name } } labels(first: 250) { nodes { id name } } } }",
        {"id": team_id},
    )
    team = ((res.get("data") or {}).get("team") or {}) if not res.get("error") else {}
    state = next((n["id"] for n in (team.get("states") or {}).get("nodes") or []
                  if n.get("name") == READY_STATUS_NAME), None)
    label = next((n["id"] for n in (team.get("labels") or {}).get("nodes") or []
                  if n.get("name") == AUTONOMY_LABEL), None)
    return state, label


def _marker(packet: dict[str, Any]) -> str:
    return f"idea `{packet.get('idea_id')}`"


def _not_found(res: dict[str, Any]) -> bool:
    return any("not found" in str(err.get("message", "")).lower()
               for err in (res.get("errors") or []) if isinstance(err, dict))


def _lookup(gql: GqlFn, uuid: str) -> dict[str, Any]:
    """The issue already carrying the reserved id: ``{"found": issue}``, ``{"absent": True}``
    or ``{"error": ...}`` when Linear could not say."""
    res = gql(
        "query($id: String!) { issue(id: $id) { id identifier url project { id } } }",
        {"id": uuid},
    )
    if res.get("error"):
        return {"error": "lookup_failed"}
    if _not_found(res):
        return {"absent": True}
    if res.get("errors"):
        return {"error": "lookup_failed"}
    issue = (res.get("data") or {}).get("issue")
    return {"found": issue} if isinstance(issue, dict) and issue.get("id") else {"error": "lookup_failed"}


def file_go_ticket(packet: dict[str, Any], *, gql: GqlFn | None = None) -> dict[str, Any]:
    """File (or link) the one build ticket for a GO'd idea.

    Returns the ticket, or ``{"error": ..., "unconfirmed": bool}``. ``unconfirmed`` is
    True when Linear may hold the ticket already (the reply was lost or the lookup
    failed); False when nothing can have been created.
    """
    project = packet.get("project") or {}
    uuid = str(packet.get("linear_issue_uuid") or "")
    if not project.get("linear_team_id") or not project.get("linear_project_id"):
        return {"error": "go_project_missing", "unconfirmed": False}
    if not uuid:
        return {"error": "reserved_id_missing", "unconfirmed": False}
    client = gql or _linear_gql
    seen = _lookup(client, uuid)
    if seen.get("error"):
        return {"error": seen["error"], "unconfirmed": True}
    if seen.get("found"):
        issue = seen["found"]
        if ((issue.get("project") or {}).get("id")) != project["linear_project_id"]:
            return {"error": "ticket_in_other_project", "unconfirmed": False,
                    "identifier": issue.get("identifier")}
        return {"id": issue.get("id"), "identifier": issue.get("identifier"), "url": issue.get("url"),
                "status": "linked", "state": READY_STATUS_NAME}
    return _create(client, packet, project, uuid)


def _create(client: GqlFn, packet: dict[str, Any], project: dict[str, Any], uuid: str) -> dict[str, Any]:
    """Send the one issueCreate, carrying the reserved id."""
    state_id, label_id = _team_ids(client, project["linear_team_id"])
    if not state_id:
        return {"error": "ready_state_missing", "unconfirmed": False}
    if not label_id:
        return {"error": "autonomy_label_missing", "unconfirmed": False}
    text = str(packet.get("text") or "").strip()
    issue_input = {
        "id": uuid,
        "teamId": project["linear_team_id"], "projectId": project["linear_project_id"],
        "stateId": state_id, "labelIds": [label_id],
        "title": (text.splitlines()[0] if text else f"Idea {packet.get('idea_id')}")[:_TITLE_MAX],
        "description": (
            f"## Idea\n{text}\n\n## Approval\nPROMOTE, then GO at {packet.get('go_at')} "
            f"for {project.get('id')} ({project.get('repo')}).\n\n"
            f"---\nFiled by the idea pipeline on execute ({_marker(packet)})."
        ),
    }
    target = {"registry_id": str(project.get("id")), "project_id": project["linear_project_id"]}
    out = _submit_issue(client, issue_input, [AUTONOMY_LABEL], target, str(project.get("repo")))
    if out.get("error"):
        # The create may have committed before the reply was lost; the next attempt
        # asks Linear for the reserved id before sending anything again.
        return {"error": out["error"], "unconfirmed": True}
    out["state"] = READY_STATUS_NAME
    return out
