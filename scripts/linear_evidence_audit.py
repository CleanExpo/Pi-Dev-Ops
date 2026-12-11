#!/usr/bin/env python3
"""linear_evidence_audit.py — flag Done tickets that carry no merge evidence.

The no-false-complete gate: any issue moved to a completed state without a
linked GitHub PR/commit attachment (Linear's GitHub integration auto-attaches
them when a PR references the identifier) gets an `unverified-complete` label
and one audit comment asking for the PR link or the `no-code-change` label.

Report-only automation: it never reopens or reassigns. Idempotent — the
comment carries a marker string and is posted at most once per issue; the
label is looked up before being applied.

Usage:
    LINEAR_API_KEY=lin_api_... python3 scripts/linear_evidence_audit.py \
        [--hours 26] [--dry-run] [--project-ids id1,id2]

Default projects: RestoreAssist + RestoreAssist V2 (RA team).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import urllib.request

log = logging.getLogger("linear_evidence_audit")

LINEAR_API_URL = "https://api.linear.app/graphql"
AUDIT_MARKER = "[evidence-audit]"
STALE_MARKER = "[stale-active]"
SUSPECT_LABEL = "unverified-complete"
EXEMPT_LABEL = "no-code-change"
DEFAULT_PROJECT_IDS = [
    "3c78358a-b558-4029-b47d-367a65beea7b",  # RestoreAssist (RA)
    "8027986f-e10d-4d46-9061-a3809e5dc8c3",  # RestoreAssist V2 (RA)
    "f45212be-3259-4bfb-89b1-54c122c939a7",  # Pi-Dev-Ops (RA)
    "3125c6e4-b729-48d4-a718-400a2b83ddc5",  # Synthex (SYN)
    "20538e04-ba27-467d-b632-1fb346063089",  # CARSI (GP)
    "b62d9b14-9d9c-46c7-a3f4-05fbd49550ff",  # Unite-Group (UNI)
    "ba150052-ff1c-4750-a0bc-7a8261d4d72b",  # DR-NRPG Contractor Go-Live (DR)
    "ec4e8059-988f-495e-8ba7-38af44073cec",  # DR-NRPG Ops (DR)
    "d2c1d63b-1e85-424d-9278-efff15b0d46b",  # Disaster Recovery Website (DR)
]
# Projects the audit never reads, labels or comments on, whatever --project-ids says.
# CCW CRM is a client's system and is hands-off for every agent (RA-8289).
HANDS_OFF_PROJECT_IDS = frozenset({
    "40c7dc3d-35ff-4e2c-ac1e-f903c1f5c856",  # CCW CRM (UNI), lower case: see canonical_id
})


def canonical_id(raw: str) -> str:
    """One spelling per project id, so a case difference cannot step round the hands-off list."""
    return raw.strip().lower()


def is_hands_off(project_id: str) -> bool:
    return canonical_id(project_id) in HANDS_OFF_PROJECT_IDS


def audited_projects(raw: str) -> list[str]:
    """The project ids to audit: the given list without blanks and hands-off projects."""
    wanted = [canonical_id(p) for p in raw.split(",") if p.strip()]
    skipped = [p for p in wanted if is_hands_off(p)]
    if skipped:
        log.warning("skipping hands-off project(s): %s", ", ".join(skipped))
    return [p for p in wanted if not is_hands_off(p)]


def may_write(api_key: str, issue: dict, allowed: list[str]) -> bool:
    """Re-read the issue's project now; write only when it is still in an audited project.

    The list queries select by project at read time, but a write later goes by issue id, so an
    issue moved into a hands-off project in between must not be touched. A failed read refuses.
    """
    try:
        data = gql(api_key, "query($id: String!) { issue(id: $id) { project { id } } }",
                   {"id": issue["id"]})
        project_id = ((data.get("issue") or {}).get("project") or {}).get("id") or ""
    except Exception as exc:  # fail closed: an unreadable project is never a licence to write
        log.warning("not writing to %s: project read failed (%s)", issue.get("identifier"), exc)
        return False
    ok = bool(project_id) and not is_hands_off(project_id) and canonical_id(project_id) in allowed
    if not ok:
        log.warning("not writing to %s: it is not in an audited project", issue.get("identifier"))
    return ok


def write_issue(api_key: str, issue: dict, allowed: list[str], query: str, variables: dict) -> bool:
    """The only way this audit mutates an issue: re-check its project, then send one mutation."""
    if not may_write(api_key, issue, allowed):
        return False
    gql(api_key, query, variables)
    return True


def gql(api_key: str, query: str, variables: dict | None = None) -> dict:
    payload = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(
        LINEAR_API_URL, data=payload,
        headers={"Authorization": api_key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.load(resp)
    if body.get("errors"):
        raise RuntimeError(f"Linear GraphQL error: {body['errors']}")
    return body["data"]


def recently_completed(api_key: str, project_ids: list[str], since: dt.datetime) -> list[dict]:
    query = """
    query($filter: IssueFilter!, $after: String) {
      issues(filter: $filter, first: 100, after: $after) {
        nodes {
          id identifier title completedAt
          team { id }
          labels { nodes { name } }
          attachments { nodes { url } }
          comments { nodes { body } }
        }
        pageInfo { hasNextPage endCursor }
      }
    }"""
    flt = {
        "project": {"id": {"in": project_ids}},
        "completedAt": {"gt": since.isoformat()},
    }
    nodes, after = [], None
    while True:
        data = gql(api_key, query, {"filter": flt, "after": after})["issues"]
        nodes += data["nodes"]
        if not data["pageInfo"]["hasNextPage"]:
            break
        after = data["pageInfo"]["endCursor"]
    return nodes


def stale_active(api_key: str, project_ids: list[str], days: int) -> list[dict]:
    """Started-state issues untouched for ≥ days — zombie In Progress/In Review."""
    query = """
    query($filter: IssueFilter!, $after: String) {
      issues(filter: $filter, first: 100, after: $after) {
        nodes {
          id identifier title updatedAt
          state { type }
          comments { nodes { body createdAt } }
        }
        pageInfo { hasNextPage endCursor }
      }
    }"""
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    flt = {
        "project": {"id": {"in": project_ids}},
        "state": {"type": {"eq": "started"}},
        "updatedAt": {"lt": cutoff.isoformat()},
    }
    nodes, after = [], None
    while True:
        data = gql(api_key, query, {"filter": flt, "after": after})["issues"]
        nodes += data["nodes"]
        if not data["pageInfo"]["hasNextPage"]:
            break
        after = data["pageInfo"]["endCursor"]
    # deliberately-parked founder-gated tickets are not zombies — don't re-ping them
    return [n for n in nodes if "AWAITING" not in n["title"].upper()]


def flag_stale(api_key: str, issue: dict, days: int, allowed: list[str]) -> bool:
    comment = (
        f"{STALE_MARKER} This issue has sat in an active state for {days}+ days with no "
        f"updates (last touch {issue['updatedAt'][:10]}). Active columns must reflect live "
        f"work: post a status update, move it back to Todo/Backlog, or close it with "
        f"evidence. Flagged by the daily audit."
    )
    return write_issue(api_key, issue, allowed, """
      mutation($input: CommentCreateInput!) {
        commentCreate(input: $input) { success }
      }""", {"input": {"issueId": issue["id"], "body": comment}})


def has_merge_evidence(issue: dict) -> bool:
    return any("github.com" in (a["url"] or "") for a in issue["attachments"]["nodes"])


def is_exempt(issue: dict) -> bool:
    return any(l["name"] == EXEMPT_LABEL for l in issue["labels"]["nodes"])


def already_flagged(issue: dict) -> bool:
    return any(AUDIT_MARKER in (c["body"] or "") for c in issue["comments"]["nodes"])


def ensure_label(api_key: str, team_id: str, name: str) -> str:
    data = gql(api_key, """
      query($teamId: String!) {
        team(id: $teamId) { labels(first: 250) { nodes { id name } } }
      }""", {"teamId": team_id})
    for lbl in data["team"]["labels"]["nodes"]:
        if lbl["name"] == name:
            return lbl["id"]
    data = gql(api_key, """
      mutation($input: IssueLabelCreateInput!) {
        issueLabelCreate(input: $input) { issueLabel { id } }
      }""", {"input": {"teamId": team_id, "name": name, "color": "#e05d44"}})
    return data["issueLabelCreate"]["issueLabel"]["id"]


def flag(api_key: str, issue: dict, label_id: str, allowed: list[str]) -> bool:
    existing = [l["name"] for l in issue["labels"]["nodes"]]
    if SUSPECT_LABEL not in existing:
        if not write_issue(api_key, issue, allowed, """
          mutation($id: String!, $labelId: String!) {
            issueAddLabel(id: $id, labelId: $labelId) { success }
          }""", {"id": issue["id"], "labelId": label_id}):
            return False
    comment = (
        f"{AUDIT_MARKER} This issue moved to Done with **no linked PR or commit**. "
        f"Evidence is required for completed work: attach the merged PR "
        f"(reference `{issue['identifier']}` in the PR title/body), or apply the "
        f"`{EXEMPT_LABEL}` label if this was legitimately non-code work. "
        f"Until then the completion claim is unverified."
    )
    return write_issue(api_key, issue, allowed, """
      mutation($input: CommentCreateInput!) {
        commentCreate(input: $input) { success }
      }""", {"input": {"issueId": issue["id"], "body": comment}})


def write_flags(api_key: str, suspects: list[dict], stale: list[dict], days: int, allowed: list[str]) -> None:
    label_cache: dict[str, str] = {}
    for i in suspects:
        team_id = i["team"]["id"]
        if team_id not in label_cache:
            label_cache[team_id] = ensure_label(api_key, team_id, SUSPECT_LABEL)
        if flag(api_key, i, label_cache[team_id], allowed):
            log.info("flagged %s — %s", i["identifier"], i["title"][:70])
    for i in stale:
        if flag_stale(api_key, i, days, allowed):
            log.info("stale-flagged %s — %s", i["identifier"], i["title"][:70])


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=26)
    ap.add_argument("--stale-days", type=int, default=14,
                    help="flag started-state issues untouched this many days (0 disables)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--project-ids", type=audited_projects, default=",".join(DEFAULT_PROJECT_IDS))
    args = ap.parse_args()

    api_key = os.environ.get("LINEAR_API_KEY", "").strip()
    if not api_key:
        log.error("LINEAR_API_KEY not set")
        return 1

    if not args.project_ids:
        log.error("no audited projects left after removing hands-off ones; nothing was queried")
        return 1

    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=args.hours)
    issues = recently_completed(api_key, args.project_ids, since)
    suspects = [
        i for i in issues
        if not has_merge_evidence(i) and not is_exempt(i) and not already_flagged(i)
    ]
    log.info("completed in window: %d | new unevidenced: %d", len(issues), len(suspects))

    stale = stale_active(api_key, args.project_ids, args.stale_days) if args.stale_days else []
    log.info("stale-active (%dd untouched): %d", args.stale_days, len(stale))

    if args.dry_run:
        for i in suspects:
            log.info("DRY-RUN would flag %s — %s", i["identifier"], i["title"][:70])
        for i in stale:
            log.info("DRY-RUN would stale-flag %s (%s) — %s", i["identifier"], i["updatedAt"][:10], i["title"][:70])
        return 0

    write_flags(api_key, suspects, stale, args.stale_days, args.project_ids)
    return 0


if __name__ == "__main__":
    sys.exit(main())
