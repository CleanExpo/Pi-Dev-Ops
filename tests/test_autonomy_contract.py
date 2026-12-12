"""
test_autonomy_contract.py — RA-1369 Linear contract compliance tests.

Locks the behaviour described in skills/pi-dev-linear-contract/SKILL.md:

  1. Block A — autonomy queue filter uses status name "Ready for Pi-Dev"
     AND label "pi-dev:autonomous" (both required).
  2. Block B — intent + scope are passed through when the poller fires
     create_session() (already tested at the inference level in
     test_autonomy_hardening.py; here we lock the ingestion path).
  3. Block C — orphan recovery transitions to "Pi-Dev: Blocked" and adds
     the "pi-dev:blocked-reason:session-lost" label, falling back
     gracefully when label creation fails.
  4. Session-start failure reverts to "Ready for Pi-Dev" (contract) with
     "Todo" fallback (pre-RA-1298 workspaces).

The tests avoid live Linear API calls by monkey-patching _gql and the
helpers. No network traffic is issued.
"""
from __future__ import annotations

import asyncio
from unittest.mock import patch

from app.server import autonomy


# ── Block A — autonomy queue filter -----------------------------------------
def test_fetch_todo_issues_filter_requires_status_and_label():
    """fetch_todo_issues must send statusName + both autonomy labels to the
    GraphQL query. Since RA-7931 it is ONE read covering every project and both
    the `pi-dev:autonomous` and `pi-dev:machine-ship` queues (b45da6aa)."""
    captured: list[dict] = []

    def fake_gql(api_key, query, variables=None):
        captured.append({"query": query, "variables": variables or {}})
        return {"issues": {"nodes": []}}

    # Use the single Pi-Dev-Ops fallback project so the test is deterministic
    # whether or not projects.json is available on the CI runner.
    with patch.object(autonomy, "_load_portfolio_projects", return_value=[{
        "project_id": "proj-a",
        "team_id":    "team-a",
        "repo_url":   "https://github.com/x/y",
        "name":       "Test",
    }]):
        with patch.object(autonomy, "_gql", side_effect=fake_gql):
            autonomy.fetch_todo_issues("k")

    # One call for the whole portfolio and both labels.
    assert len(captured) == 1
    q = captured[0]["query"]
    v = captured[0]["variables"]
    # Query shape: status name filter + labels filter (the two MUST-haves).
    assert "state: { name: { eq: $statusName }" in q
    assert "labels: { name: { in: $labelNames }" in q
    assert "project: { id: { in: $projectIds }" in q
    # Old filter disallowed — no state.type and no priority filter any more.
    assert "type: { in:" not in q, "old state.type filter must be removed"
    assert "priority:" not in q, "priority filter was removed (label + status is the contract signal)"
    assert v["statusName"] == "Ready for Pi-Dev"
    assert v["projectIds"] == ["proj-a"]
    # Both autonomy queues are read in that one call.
    assert set(v["labelNames"]) == {"pi-dev:autonomous", "pi-dev:machine-ship"}


def test_autonomy_constants_match_contract():
    """Constants are part of the public observable surface for audits."""
    assert autonomy._READY_STATUS_NAME           == "Ready for Pi-Dev"
    assert autonomy._AUTONOMY_LABEL              == "pi-dev:autonomous"
    assert autonomy._BLOCKED_STATUS_NAME         == "Pi-Dev: Blocked"
    assert autonomy._BLOCKED_REASON_SESSION_LOST == "pi-dev:blocked-reason:session-lost"


# ── Block C — orphan recovery transitions to Blocked + reason label ---------
_LOST = "pi-dev:blocked-reason:session-lost"


def _linear_with(fake_gql, ticket, moves, labels=True, ok=True):
    """RA-8753: recovery resolves the state and label ids, reads the ticket again,
    then makes ONE MoveOrphan write (status, reason label added), recorded in `moves`."""
    def gql(api_key, query, variables=None):
        if "OrphanIssueState" in query:
            return {"issue": ticket}
        if "TeamStates" in query:
            return {"team": {"states": {"nodes": [
                {"id": s, "name": s} for s in ("Pi-Dev: Blocked", "Todo")]}}}
        if labels and "TeamLabels" in query:
            return {"team": {"labels": {"nodes": [{"id": _LOST, "name": _LOST}]}}}
        if "MoveOrphan" in query:
            moves.append((variables["id"], variables["input"]))
            return {"issueUpdate": {"success": ok}}
        return fake_gql(api_key, query, variables)
    return gql


def test_orphan_recovery_transitions_to_blocked_with_reason_label():
    """Orphan (session-lost) → Pi-Dev: Blocked + pi-dev:blocked-reason:session-lost."""
    orphan_issue = {
        "id": "iss-1",
        "identifier": "RA-999",
        "title": "dead session", "state": {"name": "Pi-Dev: In Progress", "type": "started"},
        "comments": {"nodes": [
            {"body": "🤖 **Pi-CEO autonomous session started**\n\n- Session ID: `deadbeefdead`\n"},
        ]},
    }

    # Fake: no live sessions, one project, one orphan.
    moves: list[tuple[str, dict]] = []  # (issue_id, issueUpdate input)
    comments: list[tuple[str, str]]     = []

    def fake_comment(api_key, issue_id, body):
        comments.append((issue_id, body))

    def fake_gql(api_key, query, variables=None):
        # Return the orphan when _IN_PROGRESS_QUERY is issued.
        return {"project": {"issues": {"nodes": [orphan_issue]}}}

    # RA-1973 — orphan recovery now picks per-team state. Use the RA team UUID
    # so the original "Pi-Dev: Blocked" contract still applies (other teams
    # default to "Todo").
    projects = [{"project_id": "p1", "team_id": autonomy._RA_TEAM_ID, "repo_url": "x", "name": "P1"}]

    with patch.object(autonomy, "_load_portfolio_projects", return_value=projects), \
         patch.object(autonomy, "_gql", side_effect=_linear_with(fake_gql, orphan_issue, moves)), \
         patch.object(autonomy, "comment_on_issue", side_effect=fake_comment), \
         patch("app.server.sessions._sessions", {}, create=True):
        asyncio.run(autonomy._orphan_recovery("k"))

    # Review round 2 (P1): never `labelIds`, which replaces the whole set and drops
    # every label past the first page; the reason label is only ever added.
    assert moves == [("iss-1", {"stateId": "Pi-Dev: Blocked", "addedLabelIds": [_LOST]})]
    assert len(comments) == 1
    _, body = comments[0]
    assert "session-lost" in body or "session lost" in body.lower()
    assert "Pi-Dev: Blocked" in body


def test_orphan_recovery_skips_live_sessions():
    """A ticket whose session_id IS live must not be read again or written."""
    live_issue = {
        "id": "iss-ok",
        "identifier": "RA-OK",
        "title": "still running", "state": {"name": "Pi-Dev: In Progress", "type": "started"},
        "comments": {"nodes": [
            {"body": "🤖 **Pi-CEO autonomous session started**\n\n- Session ID: `abcdef123456`\n",
             "createdAt": "2026-11-30T14:09:44.280Z"},
        ]},
    }

    queries: list[str] = []

    def fake_gql(api_key, query, variables=None):
        queries.append(query)
        return {"project": {"issues": {"nodes": [live_issue]}}}

    # RA-1973 — orphan recovery now picks per-team state. Use the RA team UUID
    # so the original "Pi-Dev: Blocked" contract still applies (other teams
    # default to "Todo").
    projects = [{"project_id": "p1", "team_id": autonomy._RA_TEAM_ID, "repo_url": "x", "name": "P1"}]
    live = {"abcdef123456": object()}

    with patch.object(autonomy, "_load_portfolio_projects", return_value=projects), \
         patch.object(autonomy, "_gql", side_effect=fake_gql), \
         patch("app.server.sessions._sessions", live, create=True):
        asyncio.run(autonomy._orphan_recovery("k"))

    touched = [q for q in queries if any(
        k in q for k in ("OrphanIssueState", "TeamStates", "TeamLabels", "MoveOrphan"))]
    assert touched == [], "live session must not be read again or reverted"


def test_orphan_recovery_label_failure_does_not_block_transition():
    """Label create failure is logged but the status transition still happens."""
    orphan = {
        "id": "iss-2", "identifier": "RA-888", "title": "x",
        "state": {"name": "Pi-Dev: In Progress", "type": "started"},
        "comments": {"nodes": [{"body": "🤖 **Pi-CEO autonomous session started**\n\n"
                                          "- Session ID: `ffffeeee0000`\n"}]},
    }
    moves: list[tuple] = []
    def fake_comment(*a, **k):
        pass
    def fake_gql(api_key, query, variables=None):
        return {"project": {"issues": {"nodes": [orphan]}}}  # label create returns no id

    with patch.object(autonomy, "_load_portfolio_projects",
                      return_value=[{"project_id":"p","team_id":autonomy._RA_TEAM_ID,"repo_url":"x","name":"n"}]), \
         patch.object(autonomy, "_gql",
                      side_effect=_linear_with(fake_gql, orphan, moves, labels=False)), \
         patch.object(autonomy, "comment_on_issue", side_effect=fake_comment), \
         patch("app.server.sessions._sessions", {}, create=True):
        asyncio.run(autonomy._orphan_recovery("k"))

    assert moves == [("iss-2", {"stateId": "Pi-Dev: Blocked"})], \
        "transition must happen even if label attach fails"


def test_orphan_recovery_rejected_move_is_not_reported_as_recovered():
    """issueUpdate answering success=false writes no comment and no success event."""
    orphan = {"id": "iss-4", "identifier": "RA-666", "title": "x",
              "state": {"name": "Pi-Dev: In Progress", "type": "started"},
              "comments": {"nodes": [{"body": "🤖 **Pi-CEO autonomous session started**\n\n"
                                              "- Session ID: `bbbbcccc0000`\n"}]}}
    comments, events = [], []
    with patch.object(autonomy, "_load_portfolio_projects",
                      return_value=[{"project_id": "p", "team_id": autonomy._RA_TEAM_ID,
                                     "repo_url": "x", "name": "n"}]), \
         patch.object(autonomy, "_gql", side_effect=_linear_with(
             lambda *a: {"project": {"issues": {"nodes": [orphan]}}}, orphan, [], ok=False)), \
         patch.object(autonomy, "comment_on_issue", side_effect=lambda *a: comments.append(a)), \
         patch.object(autonomy, "_log_event", side_effect=events.append), \
         patch("app.server.sessions._sessions", {}, create=True):
        asyncio.run(autonomy._orphan_recovery("k"))
    actions = [e.get("action") for e in events]
    assert comments == [] and "orphan_recovered" not in actions
    assert "orphan_recovery_error" in actions


def test_orphan_recovery_label_failure_records_reason_and_cause():
    """RA-8064: a failed attach still records the reason, and says WHY, on the
    ticket and in the autonomy log — not only "see server log"."""
    orphan = {
        "id": "iss-3", "identifier": "RA-777", "title": "x",
        "state": {"name": "Pi-Dev: In Progress", "type": "started"},
        "comments": {"nodes": [{"body": "🤖 **Pi-CEO autonomous session started**\n\n"
                                          "- Session ID: `aaaabbbb0000`\n"}]},
    }
    comments: list[str] = []
    events: list[dict] = []

    def fake_gql(api_key, query, variables=None):
        if "issueLabelCreate" in query:
            raise RuntimeError("Linear GraphQL error: label name is reserved")
        if "TeamLabels" in query:
            return {"team": {"labels": {"nodes": []}}}
        return {"project": {"issues": {"nodes": [orphan]}}}

    with patch.object(autonomy, "_load_portfolio_projects",
                      return_value=[{"project_id": "p", "team_id": autonomy._RA_TEAM_ID,
                                     "repo_url": "x", "name": "n"}]), \
         patch.object(autonomy, "_gql", side_effect=_linear_with(fake_gql, orphan, [], False)), \
         patch.object(autonomy, "comment_on_issue",
                      side_effect=lambda k, iid, body: comments.append(body)), \
         patch.object(autonomy, "_log_event", side_effect=events.append), \
         patch("app.server.sessions._sessions", {}, create=True):
        asyncio.run(autonomy._orphan_recovery("k"))

    assert len(comments) == 1
    body = comments[0]
    assert "Blocked reason: **session-lost**" in body
    assert "label name is reserved" in body, "cause must be on the ticket"
    assert "see server log" not in body
    failed = [e for e in events if e.get("action") == "orphan_recovery_label_failed"]
    assert failed and failed[0]["ticket"] == "RA-777"
    assert failed[0]["reason"] == "session-lost"
    assert "label name is reserved" in failed[0]["error"]
    assert "iss-3" not in autonomy._LABEL_ERRORS, "error entry must not leak"


# ── Block B — intent + scope passthrough ------------------------------------
def test_infer_intent_foundation_label_maps_to_feature():
    """Contract: `foundation` → FEATURE (feature)."""
    issue = {"labels": {"nodes": [{"name": "foundation"}]}}
    assert autonomy._infer_intent(issue) == "feature"


def test_infer_intent_and_scope_contract_defaults():
    """Unknown labels + no estimate → empty intent + 15-file scope."""
    issue = {"labels": {"nodes": [{"name": "mystery"}]}}
    assert autonomy._infer_intent(issue) == ""
    assert autonomy._infer_scope(issue) == {"type": "auto-routine",
                                            "max_files_modified": 15}
