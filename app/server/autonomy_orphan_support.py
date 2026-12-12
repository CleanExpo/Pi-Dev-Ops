"""Pagination and event helpers for safe orphan-recovery retries."""

import json
from pathlib import Path

from .autonomy_orphan_queries import _COMMENT_PAGE_QUERY


def recovery_comment_present(issue: dict, gql, api_key: str, marker: str) -> bool:
    connection = issue.get("comments") or {}
    seen_cursors: set[str] = set()
    while True:
        if any(marker in (node.get("body") or "")
               for node in connection.get("nodes") or []):
            return True
        page_info = connection.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            return False
        cursor = page_info.get("endCursor")
        if not cursor or cursor in seen_cursors:
            raise RuntimeError("Linear comment pagination did not advance")
        seen_cursors.add(cursor)
        data = gql(api_key, _COMMENT_PAGE_QUERY,
                   {"issueId": issue["id"], "after": cursor})
        connection = (data.get("issue") or {}).get("comments") or {}


def issue_with_all_comments(issue: dict, gql, api_key: str) -> dict:
    """Load target-ticket comments before deciding whether its session is gone."""
    connection = issue.get("comments") or {}
    comments = list(connection.get("nodes") or [])
    seen_cursors: set[str] = set()
    while (connection.get("pageInfo") or {}).get("hasNextPage"):
        cursor = connection["pageInfo"].get("endCursor")
        if not cursor or cursor in seen_cursors:
            raise RuntimeError("Linear comment pagination did not advance")
        seen_cursors.add(cursor)
        data = gql(api_key, _COMMENT_PAGE_QUERY,
                   {"issueId": issue["id"], "after": cursor})
        connection = (data.get("issue") or {}).get("comments") or {}
        comments.extend(connection.get("nodes") or [])
    return {**issue, "comments": {"nodes": comments}}


def issue_pages(gql, api_key: str, query: str, variables: dict,
                *, paginate: bool):
    """Yield target-state pages; started-state scans retain their original bound."""
    seen_cursors: set[str] = set()
    pages: list[list[dict]] = []
    while True:
        data = gql(api_key, query, variables)
        connection = (data.get("project") or {}).get("issues") or {}
        pages.append(connection.get("nodes") or [])
        page_info = connection.get("pageInfo") or {}
        if not paginate or not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor or cursor in seen_cursors:
            raise RuntimeError("Linear issue pagination did not advance")
        seen_cursors.add(cursor)
        variables = {**variables, "after": cursor}
    for page in pages:
        yield [issue_with_all_comments(issue, gql, api_key) for issue in page]


def orphan_completion(issue: dict, label_name: str, marker: str) -> tuple[bool, bool]:
    labels = (issue.get("labels") or {}).get("nodes") or []
    comments = (issue.get("comments") or {}).get("nodes") or []
    labelled = any(n.get("name") == label_name for n in labels)
    commented = any(marker in (n.get("body") or "") for n in comments)
    return labelled, commented


def record_recovery_attempt(log_event, logged: set[str], iid: str, ident: str,
                            target: str) -> None:
    logged.discard(iid)
    log_event({"action": "orphan_recovery_attempt", "ticket": ident,
               "transition": target})


def record_recovery_success(log_event, logged: set[str], iid: str, ident: str,
                            target: str, reason: str, label_ok: bool) -> None:
    log_event({"action": "orphan_recovered", "ticket": ident,
               "transition": target, "reason_label": reason,
               "label_attached": label_ok})
    logged.add(iid)


def target_state_id(resolve, log_event, log, api_key: str, ident: str,
                    team_id: str, target: str) -> str | None:
    """The recovery status's id, or None (logged) when the team has no such status."""
    try:
        return resolve(api_key, target, team_id=team_id)
    except RuntimeError as exc:
        if "not found" not in str(exc).lower():
            raise
        log.warning("orphan-recovery: state '%s' missing on team %s for %s — skipping",
                    target, team_id, ident)
        log_event({"action": "orphan_recovery_state_missing", "ticket": ident,
                   "team_id": team_id, "target_state": target, "error": str(exc)})
        return None


def orphan_comment_body(target_state: str, label: str, label_ok: bool, label_error: str) -> str:
    if label_ok:
        label_line = f"- Label `{label}` attached.\n"
    else:
        label_line = (f"- Blocked reason: **session-lost**. The label `{label}` "
                      f"could NOT be attached ({label_error or 'no error detail returned'}), "
                      "so this comment is the reason record until the label is added.\n")
    return ("🤖 **Pi-CEO orphan recovery — session lost.**\n\n"
            "The previous Pi-CEO session claimed this ticket but is no "
            "longer running (likely a Railway restart or process crash "
            "— in-memory session state did not survive).\n\n"
            f"- Transitioned to `{target_state}`.\n"
            f"{label_line}\n"
            "A human (or the next contract-audit pass) should confirm "
            "state, remove the blocked-reason label, then move back to `Ready for Pi-Dev`.")


def recovery_success_recorded(path: Path, ident: str) -> bool:
    """Use the append-only event log to reconcile an ambiguous comment result."""
    recorded = False
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("ticket") != ident:
                    continue
                if event.get("action") == "orphan_recovered":
                    recorded = True
                elif event.get("action") in ("orphan_recovery_attempt",
                                              "orphan_recovery_error"):
                    recorded = False
    except FileNotFoundError:
        pass
    return recorded


def needs_recovery_success(path: Path, logged: set[str], iid: str, ident: str) -> bool:
    return iid not in logged and not recovery_success_recorded(path, ident)
