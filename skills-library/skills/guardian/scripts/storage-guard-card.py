#!/opt/homebrew/bin/python3
"""Board card + alert job for unite-storage-guard.sh (added 2026-11-04, Grok Bot for Phill).
Usage: storage-guard-card.py <exit_code> [issue lines on stdin]
Writes ops-board/systems/storage-guard.json (a card on the ops board, same shape as hermes-health)
and opens/refreshes W-STORAGE-GUARD in ops/jobs.json while the guard fails; closes it when it passes.
Writes jobs.json through jobs_lock.update_jobs (the shared lock protocol)."""
import datetime, json, os, sys, time
from jobs_lock import update_jobs
SSD = "/Volumes/Mini Mini 2T Storage"
OUT = os.environ.get("STORAGE_GUARD_OUT", f"{SSD}/ops-board/systems/storage-guard.json")
JOBS = os.environ.get("STORAGE_GUARD_JOBS", f"{SSD}/ops/jobs.json")
code = int(sys.argv[1]) if len(sys.argv) > 1 else 1
issues = [l.strip() for l in sys.stdin.read().splitlines() if l.strip()]
now = time.time(); stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M+10:00")
state = "GREEN" if code == 0 else "RED"
detail = "; ".join(issues)[:1500] or ("all storage links OK" if code == 0 else f"guard exited {code} (see ~/Library/Logs/unite-storage-guard.log)")
card = {"id": "storage-guard", "label": "Storage guard (Mini)", "role": "Internal drive must not fill: SSD links check, every 10 min",
        "static": True, "collected_at": now, "last_seen": int(now), "state": state,
        "checks": [{"check": "storage links", "state": state, "detail": detail}],
        "note": f"{state} at {stamp}. {detail}"}
if os.path.isdir(os.path.dirname(OUT)):
    tmp = OUT + ".tmp"; json.dump(card, open(tmp, "w"), indent=1); os.replace(tmp, OUT)
def mutate(d):
    jobs = d["jobs"] if isinstance(d, dict) else d
    job = next((j for j in jobs if j.get("id") == "W-STORAGE-GUARD"), None)
    if state == "RED":
        title = "ALERT: Mini storage guard failing (internal drive filling)"
        if job is None:
            job = {"id": "W-STORAGE-GUARD", "title": title, "owner": "Mini lead (storage guardian lane)",
                   "assigned_to": "", "priority": "P1", "created": stamp}
            jobs.append(job)
        if job.get("status") != "open" or job.get("result") != detail:
            job.update({"status": "open", "updated": stamp, "result": detail, "title": title}); return True
        return False
    if job is not None and job.get("status") == "open":
        job.update({"status": "done", "updated": stamp, "result": f"cleared {stamp}"}); return True
    return False
if os.path.isfile(JOBS):
    update_jobs(JOBS, mutate, recovery_ids=("W-STORAGE-GUARD",))
