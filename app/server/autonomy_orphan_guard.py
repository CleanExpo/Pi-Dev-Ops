"""RA-8753: orphan recovery moves only a ticket the dead session still owns.

Every Railway restart moved finished tickets from In Review to Pi-Dev: Blocked.
The recovery read asked for every "started" ticket and never looked at which
status it had, and after a restart no old session is live, so another worker's
takeover comment counted for nothing. A ticket recovery would move must show,
on the listed copy and again on a fresh read taken after every id is resolved
and immediately before the one write:

1. the claim status (`CLAIM_STATUS_NAME`);
2. no live session among the sessions its comments name, with the local
   session registry sampled at each check, not once per scan;
3. no takeover or other non-Pi-CEO comment since the session last spoke.

Any doubt is a skip, recorded as an `orphan_recovery_skipped` event with the
reason. All Linear comments are posted under one user, so authorship cannot
tell a person from Pi-CEO; the comment's own format does, read from its start.
"""

import re
from datetime import datetime

from .autonomy_eligibility import CLAIM_STATUS_NAME
from .autonomy_orphan_queries import _ISSUE_STATE_QUERY

# The agreed takeover marker: a worker taking over a claimed ticket starts its
# comment with this text. It holds until a new Pi-CEO session starts.
TAKEOVER_MARKER = "Takeover by"
# The poller's session-start comment, anchored at the start (autonomy.py).
SESSION_START_HEADING = "🤖 **Pi-CEO autonomous session started**"
PULSE_PREFIX = "**Pulse**"
# Comments Pi-CEO itself posts (session start, orphan recovery, pulse, alert).
_AUTOMATED_PREFIXES = ("🤖 **Pi-CEO", PULSE_PREFIX, "🚨 **Stuck-phase alert**")
_SESSION_ID = re.compile(r"Session ID:\s*`[0-9a-f]{8,}`")


def _body(comment: dict) -> str:
    return (comment.get("body") or "").lstrip()


def _is_start(body: str) -> bool:
    return body.startswith(SESSION_START_HEADING) and bool(_SESSION_ID.search(body))


def _when(comment: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(comment["createdAt"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def _latest(comments: list[dict], match) -> datetime | None:
    known = [t for t in (_when(c) for c in comments if match(_body(c))) if t is not None]
    return max(known) if known else None


def _newer(comment: dict, since: datetime | None) -> bool:
    """Unknown times count as newer: a skip is the safe mistake."""
    when = _when(comment)
    return when is None or since is None or when > since


def superseded_reason(comments: list[dict]) -> str | None:
    """'takeover' or 'newer_comment' when the session no longer owns the ticket."""
    started = _latest(comments, _is_start)
    spoke = _latest(comments, lambda b: _is_start(b) or b.startswith(PULSE_PREFIX))
    others = [c for c in comments if not _body(c).startswith(_AUTOMATED_PREFIXES)]
    if any(_body(c).startswith(TAKEOVER_MARKER) and _newer(c, started) for c in others):
        return "takeover"
    if any(_newer(c, spoke) for c in others):
        return "newer_comment"
    return None


def _block_reason(issue: dict, owner_gone) -> str | None:
    if ((issue.get("state") or {}).get("name") or "") != CLAIM_STATUS_NAME:
        return "not_claim_status"
    if not owner_gone(issue):
        return "live_session"
    return superseded_reason((issue.get("comments") or {}).get("nodes") or [])


def _skip(issue: dict, reason: str, log_event) -> None:
    log_event({"action": "orphan_recovery_skipped", "ticket": issue.get("identifier", "?"),
               "reason": reason, "state": (issue.get("state") or {}).get("name")})


def listed_owner_gone(issue: dict, owner_gone, log_event) -> bool:
    """The listed copy alone: True when recovery may go on to resolve ids."""
    reason = _block_reason(issue, owner_gone)
    if reason:
        _skip(issue, reason, log_event)
    return reason is None


def fresh_if_owner_gone(gql, api_key: str, issue: dict, owner_gone, log_event) -> dict | None:
    """Read the ticket again; return it only if it still qualifies.

    Its comments are judged together with the listed ones, so the order Linear
    returns `first: 50` in is not relied on. Read errors propagate."""
    fresh = (gql(api_key, _ISSUE_STATE_QUERY, {"issueId": issue["id"]}) or {}).get("issue")
    if not fresh:
        _skip(issue, "reread_empty", log_event)
        return None
    seen = (issue.get("comments") or {}).get("nodes") or []
    newer = (fresh.get("comments") or {}).get("nodes") or []
    merged = {**issue, **fresh, "comments": {"nodes": seen + newer}}
    reason = _block_reason(merged, owner_gone)
    if reason:
        _skip(merged, "state_changed" if reason == "not_claim_status" else reason, log_event)
        return None
    return merged
