"""RA-8753: startup orphan recovery moves only a ticket still in the claim status.

Every Railway restart moved finished In Review tickets to Pi-Dev: Blocked,
because the recovery read asked for every "started" ticket and nothing checked
which status it had. The fakes here return the planted ticket for ANY claim-scan
query, so the code's own status check is tested, not only the query filter.
"""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from app.server import autonomy

_CLAIM = "Pi-Dev: In Progress"
_STARTED = {"body": "🤖 **Pi-CEO autonomous session started**\n\n- Session ID: `deadbeefdead`\n",
            "createdAt": "2026-11-30T14:09:44.280Z"}
_PULSE = {"body": "**Pulse** 2026-11-30T15:14:21Z\nPhase: `running`\nSession: `deadbeef`",
          "createdAt": "2026-11-30T15:14:21.453Z"}
_TEAMS = [(autonomy._RA_TEAM_ID, "Pi-Dev: Blocked"), (autonomy._DR_NRPG_TEAM_ID, "Todo")]


def _linear(ticket, queries, fresh_state, reread, reread_comments, on_reread=None):
    """A fake Linear: the planted ticket for any claim scan, and the fresh read."""
    def gql(api_key, query, variables=None):
        queries.append((query, dict(variables or {})))
        if "OrphanIssueState" in query:
            if isinstance(reread, Exception):
                raise reread
            if on_reread:
                on_reread()
            fresh = list(ticket["comments"]["nodes"]) + list(reread_comments)
            return {"issue": {"id": "iss-9", "state": {"name": fresh_state},
                              "comments": {"nodes": fresh}}}
        if "RecoveryTargetPiCeoIssues" in query:
            hit = ticket["state"]["name"] == variables["targetState"]
            return {"project": {"issues": {"nodes": [ticket] if hit else []}}}
        return {"project": {"issues": {"nodes": [ticket]}}}
    return gql


def _recover(team_id, state, *, comments=None, reread=None, reread_comments=(), live=None,
             on_reread=None):
    """Run the real startup recovery once; return (writes, events, queries).

    Ids resolve to their names. `queries` also records the two id lookups as
    "<state ids>" and "<label ids>", so the order of reads and writes is visible."""
    ticket = {"id": "iss-9", "identifier": "RA-8753X", "title": "t",
              "state": {"name": state, "type": "started"}, "labels": {"nodes": [{"id": "keep"}]},
              "comments": {"nodes": comments or [_STARTED, _PULSE]}}
    writes, events, queries = [], [], []

    def move(k, iid, state_id, label_id):
        queries.append(("<move>", {}))
        writes.extend([("move", state_id), ("added", label_id)])

    project = {"project_id": "p1", "team_id": team_id, "repo_url": "x", "name": "P"}
    with patch.object(autonomy, "_load_portfolio_projects", return_value=[project]), \
         patch.object(autonomy, "_gql", side_effect=_linear(
             ticket, queries, reread or state, reread, reread_comments, on_reread)), \
         patch.object(autonomy, "_resolve_state_id", side_effect=lambda k, s, team_id=None:
                      queries.append(("<state ids>", {})) or s), \
         patch.object(autonomy, "_resolve_or_create_label_detail", side_effect=lambda k, t, n:
                      queries.append(("<label ids>", {})) or (n, "")), \
         patch.object(autonomy, "move_issue", side_effect=move), \
         patch.object(autonomy, "add_label_to_issue",
                      side_effect=lambda k, i, t, n: writes.append(("label", n)) or True), \
         patch.object(autonomy, "comment_on_issue",
                      side_effect=lambda k, i, b: writes.append(("comment", b[:40]))), \
         patch.object(autonomy, "_log_event", side_effect=events.append), \
         patch.object(autonomy, "_logged_orphan_recoveries", set()), \
         patch.object(autonomy, "needs_recovery_success", lambda *a: True), \
         patch("app.server.sessions._sessions", live or {}, create=True):
        asyncio.run(autonomy._orphan_recovery("k"))
    return writes, events, queries


def _skips(events):
    return [e.get("reason") for e in events if e.get("action") == "orphan_recovery_skipped"]


def test_recovery_read_asks_only_for_the_claim_status():
    from app.server import autonomy_eligibility
    assert autonomy_eligibility.CLAIM_STATUS_NAME == _CLAIM
    q = autonomy._IN_PROGRESS_QUERY
    assert "type: { in:" not in q, "a state-type filter also matches In Review"
    assert "$claimState" in q
    _, _, queries = _recover(autonomy._RA_TEAM_ID, _CLAIM)
    scans = [v for q, v in queries if "InProgressPiCeoIssues" in q]
    assert scans == [{"projectId": "p1", "claimState": _CLAIM}]


def test_claim_sets_the_same_status_constant(monkeypatch):
    from app.server import autonomy_eligibility
    moved = []
    monkeypatch.setattr(autonomy.session_lease, "claim_linear_ticket", lambda ident: True)
    monkeypatch.setattr(autonomy_eligibility, "CLAIM_STATUS_NAME", "Claim-Probe")
    monkeypatch.setattr(autonomy, "CLAIM_STATUS_NAME", "Claim-Probe", raising=False)
    monkeypatch.setattr(autonomy, "transition_issue",
                        lambda k, i, s, team_id=None: moved.append(s))
    cfg = type("C", (), {"LINEAR_API_KEY": "k"})()
    assert autonomy._transition_to_in_progress(cfg, "i", "RA-1", "t", "team") == "Claim-Probe"
    assert moved == ["Claim-Probe"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_claimed_ticket_with_dead_session_is_moved(team_id, target):
    writes, events, _ = _recover(team_id, _CLAIM)
    assert ("move", target) in writes
    assert ("added", "pi-dev:blocked-reason:session-lost") in writes
    assert _skips(events) == []


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_fresh_read_comes_after_every_lookup_and_right_before_the_one_write(team_id, target):
    """Review round 1 (P1): a status change during the label or state lookup was
    overwritten because those reads sat between the fresh read and the move."""
    _, _, queries = _recover(team_id, _CLAIM)
    steps = ["<state ids>" if q == "<state ids>" else "<label ids>" if q == "<label ids>"
             else "<move>" if q == "<move>" else "reread" if "OrphanIssueState" in q else None
             for q, _ in queries]
    steps = [s for s in steps if s]
    assert steps == ["<state ids>", "<label ids>", "reread", "<move>"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_a_takeover_quoting_the_session_heading_still_counts(team_id, target):
    """Review round 1 (P1): only a comment that STARTS with the heading is a session start."""
    quoted = {"body": "Takeover by night shift. Rechecking **Pi-CEO autonomous session started**.",
              "createdAt": "2026-11-30T17:48:23.866Z"}
    note = {"body": "Note: 🤖 **Pi-CEO autonomous session started** - Session ID: `abcdef123456`",
            "createdAt": "2026-11-30T17:50:00.000Z"}
    for extra in ({"comments": [_STARTED, _PULSE, quoted]}, {"reread_comments": [quoted]}):
        writes, events, _ = _recover(team_id, _CLAIM, **extra)
        assert writes == [] and _skips(events) == ["takeover"]
    writes, events, _ = _recover(team_id, _CLAIM, comments=[_STARTED, _PULSE, note])
    assert writes == [] and _skips(events) == ["newer_comment"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_a_live_session_seen_only_on_the_fresh_read_skips(team_id, target):
    """Review round 1 (P1): the fresh read named a running session; it was still blocked."""
    live = {**_STARTED, "body": _STARTED["body"].replace("deadbeefdead", "123456abcdef"),
            "createdAt": "2026-11-30T17:48:23.866Z"}
    running = {"123456abcdef": type("S", (), {"status": "running"})()}
    writes, events, _ = _recover(team_id, _CLAIM, reread_comments=[live], live=running)
    assert writes == [] and _skips(events) == ["live_session"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
@pytest.mark.parametrize("state", ["In Review", "In Progress", "Todo", "Done"])
def test_ticket_outside_the_claim_status_is_never_touched(team_id, target, state):
    writes, events, _ = _recover(team_id, state)
    assert writes == [], f"{state} ticket was written to: {writes}"


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_status_changed_between_read_and_write_writes_nothing(team_id, target):
    writes, events, queries = _recover(team_id, _CLAIM, reread="In Review")
    assert writes == [], "the re-read must come before the first write"
    assert any("OrphanIssueState" in q for q, _ in queries)
    assert _skips(events) == ["state_changed"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_newer_takeover_comment_skips_and_logs(team_id, target):
    takeover = {"body": "Takeover by overnight run `ra-overnight-x`. Building locally.",
                "createdAt": "2026-11-30T17:48:23.866Z"}
    writes, events, _ = _recover(team_id, _CLAIM, comments=[_STARTED, _PULSE, takeover])
    assert writes == []
    assert _skips(events) == ["takeover"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_newer_human_comment_skips(team_id, target):
    human = {"body": "I am fixing this by hand, leave it.",
             "createdAt": "2026-11-30T16:00:00.000Z"}
    writes, events, _ = _recover(team_id, _CLAIM, comments=[_STARTED, _PULSE, human])
    assert writes == []
    assert _skips(events) == ["newer_comment"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_takeover_holds_until_a_new_session_starts(team_id, target):
    """A late pulse from the dead session must not undo a takeover."""
    takeover = {"body": "Takeover by overnight run `ra-overnight-x`.",
                "createdAt": "2026-11-30T15:00:00.000Z"}
    writes, events, _ = _recover(team_id, _CLAIM, comments=[_STARTED, takeover, _PULSE])
    assert writes == [] and _skips(events) == ["takeover"]
    restarted = {**_STARTED, "createdAt": "2026-11-30T16:00:00.000Z"}
    writes, events, _ = _recover(team_id, _CLAIM,
                                 comments=[_STARTED, takeover, restarted])
    assert ("move", target) in writes


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_takeover_posted_after_the_scan_is_seen_by_the_reread(team_id, target):
    late = [{"body": "Takeover by overnight run `ra-overnight-y`.",
             "createdAt": "2026-11-30T17:48:23.866Z"}]
    writes, events, _ = _recover(team_id, _CLAIM, reread_comments=late)
    assert writes == [] and _skips(events) == ["takeover"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_comment_without_a_timestamp_counts_as_newer(team_id, target):
    writes, events, _ = _recover(team_id, _CLAIM,
                                 comments=[_STARTED, _PULSE, {"body": "hand edit"}])
    assert writes == [] and _skips(events) == ["newer_comment"]


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_failed_reread_writes_nothing(team_id, target):
    writes, _, _ = _recover(team_id, _CLAIM, reread=RuntimeError("Linear 500"))
    assert writes == []


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_human_comment_older_than_the_last_pulse_does_not_skip(team_id, target):
    human = {"body": "Looks good so far.", "createdAt": "2026-11-30T14:30:00.000Z"}
    stuck = {"body": "🚨 **Stuck-phase alert** — session has been in `running` for 30 min.",
             "createdAt": "2026-11-30T15:20:00.000Z"}
    writes, events, _ = _recover(team_id, _CLAIM,
                                 comments=[_STARTED, human, _PULSE, stuck])
    assert ("move", target) in writes
    assert _skips(events) == []


def test_started_scan_checks_live_session_beyond_first_comment_page():
    issue = {"id": "issue-1", "state": {"name": _CLAIM}, "comments": {"nodes": [
        {"body": "Session ID: `abc12345abcd`"}],
        "pageInfo": {"hasNextPage": True, "endCursor": "comment-5"}}}

    def gql(_key, query, variables):
        if "OrphanCommentPage" in query:
            assert variables["after"] == "comment-5"
            return {"issue": {"comments": {"nodes": [
                {"body": "Session ID: `fedcba987654`"}],
                "pageInfo": {"hasNextPage": False}}}}
        assert variables == {"projectId": "p1", "claimState": _CLAIM}
        return {"project": {"issues": {"nodes": [issue]}}}

    pages = list(autonomy.issue_pages(gql, "test-key", autonomy._IN_PROGRESS_QUERY,
                                      {"projectId": "p1", "claimState": _CLAIM}, paginate=False))
    assert not autonomy._is_pi_ceo_orphan(pages[0][0], {"fedcba987654"})


@pytest.mark.parametrize("team_id,target", _TEAMS)
def test_a_session_that_resumes_during_the_scan_is_not_moved(team_id, target):
    """Review round 2 (P1): liveness was a snapshot taken before the scan, so a
    session interrupted at scan start and running again by the fresh read was moved."""
    session = type("S", (), {"status": "interrupted"})()
    resume = lambda: setattr(session, "status", "building")  # noqa: E731
    writes, events, _ = _recover(team_id, _CLAIM, live={"deadbeefdead": session},
                                 on_reread=resume)
    assert writes == [] and _skips(events) == ["live_session"]
