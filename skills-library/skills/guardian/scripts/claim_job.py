#!/usr/bin/env python3
"""Upsert the M-PROOF-LOOP-RESUME row in ops/jobs.json through the shared lock (guardian jobs_lock).
The SOT SessionStart hook injects open jobs into every session on every machine, so this row is how
any later session finds the watcher state file. Usage: claim_job.py "<blocker text>" [status]"""
import os, sys, time
# The legacy ops/resume-loop entry point and the candidate bin copy use one deployed writer.
# A sibling module wins for the canonical source/test tree; legacy entry points use ~/.local/bin.
if not os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "jobs_lock.py")):
    sys.path.insert(0, os.path.expanduser("~/.local/bin"))
from jobs_lock import update_jobs

J = os.environ.get("RESUME_BOARD_PATH", "/Volumes/Mini Mini 2T Storage/ops/jobs.json")
blocker = sys.argv[1]
status = sys.argv[2] if len(sys.argv) > 2 else "doing"
now = time.strftime("%Y-%m-%dT%H:%M%z")


def mutate(d):
    jobs = d["jobs"]
    row = next((j for j in jobs if j.get("id") == "M-PROOF-LOOP-RESUME"), None)
    if row is None:
        row = {"id": "M-PROOF-LOOP-RESUME", "created": now}
        jobs.append(row)
    row.update({
        "title": "Proof Loop resume: read ops/resume-loop/state.json first; it names the next gated action per stream",
        "owner": "Mini lead (bg job 1d55ee4a)", "claimed_by": "Mini bg job 1d55ee4a",
        "priority": "P1", "status": status, "blocker": blocker, "updated": now})
    return True


print(update_jobs(J, mutate))
