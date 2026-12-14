"""GO → one Linear build ticket, in the project Phill chose (W1b; RA-9121).

``try_execute_idea`` files exactly one ticket in Ready for Pi-Dev with
``pi-dev:autonomous`` — the one signal every executor admits through
``issue_is_claimable``. It starts nothing itself: a runner or the poller picks the
ticket up like any other approved work.

The target is the project bound to the packet at GO (``packet["project"]``). There is
no environment default: a packet without a bound project files nothing.

Exactly once, in two parts:
- Earlier filings. Before an idea's first reserved id, the whole Linear workspace is
  searched for the footer every filing of this idea has carried, old code included.
  The old code could create a ticket and crash before saving anything, so the stored
  packet alone can never prove there is no earlier job. Found in the bound project:
  linked. Found elsewhere: refused with its identifier. Search unanswered: no create.
- Lost replies. The packet then reserves a UUID (``linear_issue_uuid``) and saves it
  before any create. Each attempt asks Linear for that id first and creates only when
  Linear says it does not exist, sending the same id. Linear refuses a second issue
  with one id, so a lost reply can never become two jobs.
"""
from __future__ import annotations

import uuid as uuidlib
from typing import Any, Callable

from ..autonomy_eligibility import AUTONOMY_LABEL, READY_STATUS_NAME
from ..goal_ticket import _linear_gql, _submit_issue

GqlFn = Callable[..., dict[str, Any]]
SaveFn = Callable[[dict[str, Any]], Any]
_TITLE_MAX = 200


def _failed(res: dict[str, Any]) -> str | None:
    """A request that did not get an answer: the sanitised reason, else None."""
    if res.get("error") == "no_api_key":
        return "linear_not_configured"
    if res.get("error"):
        return "linear_unreachable"
    return None


def _team_ids(gql: GqlFn, team_id: str) -> tuple[str | None, str | None, str | None]:
    """(Ready for Pi-Dev state id, pi-dev:autonomous label id, failure) on the team."""
    res = gql(
        "query($id: String!) { team(id: $id) {"
        " states { nodes { id name } } labels(first: 250) { nodes { id name } } } }",
        {"id": team_id},
    )
    failure = _failed(res) or ("team_lookup_failed" if res.get("errors") else None)
    if failure:
        return None, None, failure
    team = (res.get("data") or {}).get("team") or {}
    state = next((n["id"] for n in (team.get("states") or {}).get("nodes") or []
                  if n.get("name") == READY_STATUS_NAME), None)
    label = next((n["id"] for n in (team.get("labels") or {}).get("nodes") or []
                  if n.get("name") == AUTONOMY_LABEL), None)
    return state, label, None


def _marker(packet: dict[str, Any]) -> str:
    return f"idea `{packet.get('idea_id')}`"


def footer(packet: dict[str, Any]) -> str:
    """The last line of every filing of this idea, before and after RA-9121."""
    return f"Filed by the idea pipeline on execute ({_marker(packet)})."


def _not_found(res: dict[str, Any]) -> bool:
    return any("not found" in str(err.get("message", "")).lower()
               for err in (res.get("errors") or []) if isinstance(err, dict))


def _lookup(gql: GqlFn, uuid: str) -> dict[str, Any]:
    """The issue carrying the reserved id: ``{"found": issue}``, ``{"absent": True}``
    or ``{"error": reason}`` when Linear could not say."""
    res = gql(
        "query($id: String!) { issue(id: $id) { id identifier url project { id } } }",
        {"id": uuid},
    )
    failure = _failed(res)
    if failure:
        return {"error": failure}
    if _not_found(res):
        return {"absent": True}
    issue = (res.get("data") or {}).get("issue")
    if res.get("errors") or not isinstance(issue, dict) or not issue.get("id"):
        return {"error": "lookup_failed"}
    return {"found": issue}


def _earlier(gql: GqlFn, packet: dict[str, Any]) -> dict[str, Any]:
    """An earlier filing of this idea anywhere in the workspace (see module notes)."""
    line = footer(packet)
    res = gql(
        "query($marker: String!) { issues(first: 10, filter: {"
        " description: { contains: $marker } }) {"
        " nodes { id identifier url description project { id } } } }",
        {"marker": line},
    )
    failure = _failed(res) or ("search_failed" if res.get("errors") else None)
    if failure:
        return {"error": failure}
    nodes = ((res.get("data") or {}).get("issues") or {}).get("nodes")
    if not isinstance(nodes, list):
        return {"error": "search_failed"}
    # Copied text is not a filing: the footer must be the description's own last line.
    real = [n for n in nodes if str(n.get("description") or "").rstrip().endswith(line)]
    return {"found": real[0]} if real else {"absent": True}


def _linked(issue: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    if ((issue.get("project") or {}).get("id")) != project["linear_project_id"]:
        return {"error": "filed_in_other_project", "unconfirmed": False, "identifier": issue.get("identifier")}
    return {"id": issue.get("id"), "identifier": issue.get("identifier"), "url": issue.get("url"),
            "status": "linked", "state": READY_STATUS_NAME}


def file_go_ticket(packet: dict[str, Any], *, gql: GqlFn | None = None,
                   save: SaveFn | None = None) -> dict[str, Any]:
    """File (or link) the one build ticket for a GO'd idea.

    ``save`` persists the packet (the caller holds the store lock); it runs before any
    request that could create. Returns the ticket, or ``{"error": ..., "unconfirmed":
    bool}``: ``unconfirmed`` True when Linear may hold the ticket already.
    """
    project = packet.get("project") or {}
    if not project.get("linear_team_id") or not project.get("linear_project_id"):
        return {"error": "go_project_missing", "unconfirmed": False}
    client = gql or _linear_gql
    persist = save or (lambda _p: None)
    if not packet.get("linear_issue_uuid"):
        earlier = _earlier(client, packet)
        if earlier.get("error"):
            return {"error": earlier["error"], "unconfirmed": False}
        if earlier.get("found"):
            return _linked(earlier["found"], project)
        packet["linear_issue_uuid"] = str(uuidlib.uuid4())
        persist(packet)
    seen = _lookup(client, str(packet["linear_issue_uuid"]))
    if seen.get("error"):
        return {"error": seen["error"], "unconfirmed": True}
    if seen.get("found"):
        return _linked(seen["found"], project)
    return _create(client, packet, project, persist)


def _create(client: GqlFn, packet: dict[str, Any], project: dict[str, Any], persist: SaveFn) -> dict[str, Any]:
    """Send the one issueCreate, carrying the reserved id."""
    state_id, label_id, failure = _team_ids(client, project["linear_team_id"])
    if failure:
        return {"error": failure, "unconfirmed": False}
    if not state_id:
        return {"error": "ready_state_missing", "unconfirmed": False}
    if not label_id:
        return {"error": "autonomy_label_missing", "unconfirmed": False}
    text = str(packet.get("text") or "").strip()
    issue_input = {
        "id": str(packet["linear_issue_uuid"]),
        "teamId": project["linear_team_id"], "projectId": project["linear_project_id"],
        "stateId": state_id, "labelIds": [label_id],
        "title": (text.splitlines()[0] if text else f"Idea {packet.get('idea_id')}")[:_TITLE_MAX],
        "description": (
            f"## Idea\n{text}\n\n## Approval\nPROMOTE, then GO at {packet.get('go_at')} "
            f"for {project.get('id')} ({project.get('repo')}).\n\n---\n{footer(packet)}"
        ),
    }
    # Saved before sending: if the process dies mid-request, the idea reads
    # "unconfirmed" (it may exist), never "waiting".
    packet["filing"] = {"state": "unconfirmed", "reason": "sent to Linear, not yet confirmed", "at": None}
    persist(packet)
    target = {"registry_id": str(project.get("id")), "project_id": project["linear_project_id"]}
    out = _submit_issue(client, issue_input, [AUTONOMY_LABEL], target, str(project.get("repo")))
    if out.get("error"):
        # The create may have committed before the reply was lost; the next attempt
        # asks Linear for the reserved id before sending anything again.
        return {"error": _failed(out) or str(out["error"]), "unconfirmed": True}
    out["state"] = READY_STATUS_NAME
    return out
