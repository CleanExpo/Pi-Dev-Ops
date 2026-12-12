"""RA-8753: orphan recovery moves only a ticket the dead session still owns.

Every Railway restart moved finished tickets from In Review to Pi-Dev: Blocked.
The recovery read asked for every "started" ticket and never looked at which
status it had, and after a restart no old session is live, so another worker's
takeover comment counted for nothing. Before recovery writes anything to a
ticket it is about to move, `recovery_allowed` requires, in this order:

1. the listed status is the claim status (`CLAIM_STATUS_NAME`);
2. nobody took over or commented since the session last spoke;
3. a fresh read of the ticket, taken immediately before the first write,
   still satisfies 1 and 2.

Any doubt is a skip, recorded as an `orphan_recovery_skipped` event with the
reason. All Linear comments are posted under one user, so authorship cannot
tell a person from Pi-CEO; the comment's own format does.
"""

from datetime import datetime

from .autonomy_eligibility import CLAIM_STATUS_NAME
from .autonomy_orphan_queries import _ISSUE_STATE_QUERY

# The agreed takeover marker: a worker taking over a claimed ticket starts its
# comment with this text. It holds until a new Pi-CEO session starts.
TAKEOVER_MARKER = "Takeover by"
SESSION_START_MARKER = "**Pi-CEO autonomous session started**"
PULSE_PREFIX = "**Pulse**"
# Comments Pi-CEO itself posts (session start, orphan recovery, pulse, alert).
_AUTOMATED_PREFIXES = ("🤖 **Pi-CEO", PULSE_PREFIX, "🚨 **Stuck-phase alert**")


def _body(comment: dict) -> str:
    return (comment.get("body") or "").lstrip()


def _when(comment: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(comment["createdAt"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def _latest(comments: list[dict], match) -> datetime | None:
    times = [_when(c) for c in comments if match(_body(c))]
    known = [t for t in times if t is not None]
    return max(known) if known else None


def _newer(comment: dict, since: datetime | None) -> bool:
    """Unknown times count as newer: a skip is the safe mistake."""
    when = _when(comment)
    return when is None or since is None or when > since


def superseded_reason(comments: list[dict]) -> str | None:
    """'takeover' or 'newer_comment' when the session no longer owns the ticket."""
    started = _latest(comments, lambda b: SESSION_START_MARKER in b)
    spoke = _latest(comments, lambda b: SESSION_START_MARKER in b
                    or b.startswith(PULSE_PREFIX))
    others = [c for c in comments if not _body(c).startswith(_AUTOMATED_PREFIXES)]
    if any(_body(c).startswith(TAKEOVER_MARKER) and _newer(c, started) for c in others):
        return "takeover"
    if any(_newer(c, spoke) for c in others):
        return "newer_comment"
    return None


def _block_reason(issue: dict) -> str | None:
    if ((issue.get("state") or {}).get("name") or "") != CLAIM_STATUS_NAME:
        return "not_claim_status"
    return superseded_reason((issue.get("comments") or {}).get("nodes") or [])


def _reread_reason(gql, api_key: str, issue: dict) -> str | None:
    fresh = (gql(api_key, _ISSUE_STATE_QUERY, {"issueId": issue["id"]}) or {}).get("issue")
    if not fresh:
        return "reread_empty"
    seen = (issue.get("comments") or {}).get("nodes") or []
    newer = (fresh.get("comments") or {}).get("nodes") or []
    reason = _block_reason({**fresh, "comments": {"nodes": seen + newer}})
    return "state_changed" if reason == "not_claim_status" else reason


def recovery_allowed(gql, api_key: str, issue: dict, log_event) -> bool:
    """True only when recovery may move this ticket now. Read errors propagate."""
    reason = _block_reason(issue) or _reread_reason(gql, api_key, issue)
    if reason is None:
        return True
    log_event({"action": "orphan_recovery_skipped", "ticket": issue.get("identifier", "?"),
               "reason": reason, "state": (issue.get("state") or {}).get("name")})
    return False
