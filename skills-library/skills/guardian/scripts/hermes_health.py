#!/opt/homebrew/bin/python3
"""Hermes health check for the Mac Mini (installed 26/10/2026 by the MacBook lead).

Runs every 30 minutes from launchd (com.unite.hermes-health). It catches the failure kinds that
stalled the Hermes Kanban board on 26/10/2026 before they pile up again:

  1. A profile that kanban review workers run under is missing the force-loaded sdlc-review skill
     (profiles made with --no-skills): every review worker exits code 1. REPAIRED here by copying
     the bundled skill into that profile; nothing else is changed.
  2. Crash / spawn_failed spikes per profile in the last 2 hours (reported with the top error).
  3. Blocked tasks piling up (reported; archiving stays a deliberate, backed-up action).
  4. git index.lock files older than 24 h in repos the board works in, with no git process there.
  5. More than one `git repack` running on the same store at once.

Output: ops-board/systems/hermes-health.json (a card on Phill's ops board) and one alert job,
W-HERMES-HEALTH, in ops/jobs.json: opened or refreshed while anything is red, closed when green.
A check that cannot run is reported UNKNOWN, never green.
"""
import datetime
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import time
from jobs_lock import update_jobs

HOME = os.path.expanduser("~")
HERMES = f"{HOME}/.hermes"
RUNTIME = f"{HOME}/hermes-runtime/hermes-agent"
BOARD_DB = os.environ.get("HH_BOARD_DB") or f"{HERMES}/kanban/boards/unite-group-portfolio-ops/kanban.db"
SSD = "/Volumes/Mini Mini 2T Storage"
OUT = os.environ.get("HH_OUT") or f"{SSD}/ops-board/systems/hermes-health.json"
JOBS = os.environ.get("HH_JOBS") or f"{SSD}/ops/jobs.json"
LOG = os.environ.get("HH_LOG") or f"{HOME}/Library/Logs/hermes-health.log"
FORCED_SKILL = ("devops", "sdlc-review")
WINDOW_S = 2 * 3600
CRASH_RED, SPAWN_RED, BLOCKED_AMBER = 3, 5, 100

def log(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%F %T} {msg}\n")


def check(name, state, detail):
    checks.append({"check": name, "state": state, "detail": detail})


def update_alert(jobs_path, worst, checks, stamp, summary):
    """Commit only this check's alert through the shared guarded transaction."""
    alarm = worst in ("RED", "UNKNOWN")
    def mutate(d):
        jobs = d["jobs"] if isinstance(d, dict) else d
        job = next((j for j in jobs if j.get("id") == "W-HERMES-HEALTH"), None)
        changed = False
        detail = "; ".join(f"{c['check']}: {c['detail']}" for c in checks if c["state"] in ("RED", "UNKNOWN"))
        if alarm:
            if job is None:
                job = {"id": "W-HERMES-HEALTH", "title": "ALERT: Hermes Kanban health check is " + worst,
                       "owner": "Mini lead", "assigned_to": "", "priority": "P1", "created": stamp}
                jobs.append(job)
            if job.get("status") != "open" or job.get("result") != detail:
                job.update({"status": "open", "updated": stamp, "result": detail,
                            "title": "ALERT: Hermes Kanban health check is " + worst})
                changed = True
        elif job is not None and job.get("status") == "open":
            job.update({"status": "done", "updated": stamp, "result": f"cleared {stamp}: {summary}"})
            changed = True
        return changed
    return update_jobs(jobs_path, mutate, recovery_ids=("W-HERMES-HEALTH",))


def main():
    global now, stamp, checks
    now = time.time()
    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M+10:00")
    checks = []  # (name, state GREEN|AMBER|RED|UNKNOWN, detail)


    # 1. forced review skill present in every profile
    try:
        src = os.path.join(RUNTIME, "skills", *FORCED_SKILL)
        if not os.path.isfile(os.path.join(src, "SKILL.md")):
            check("review skill", "UNKNOWN", f"bundled source missing at {src}")
        else:
            homes = [HERMES] + sorted(glob.glob(f"{HERMES}/profiles/*/"))
            repaired = []
            for h in homes:
                h = h.rstrip("/")
                if not os.path.isfile(os.path.join(h, "config.yaml")):
                    continue
                dst = os.path.join(h, "skills", *FORCED_SKILL)
                if not os.path.isfile(os.path.join(dst, "SKILL.md")):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copytree(src, dst)
                    repaired.append(os.path.basename(h) or "default")
                    log(f"installed {'/'.join(FORCED_SKILL)} into {h}")
            if repaired:
                check("review skill", "AMBER", "was missing, installed now in: " + ", ".join(repaired))
            else:
                check("review skill", "GREEN", f"present in all {len(homes)} homes")
    except Exception as e:  # noqa: BLE001
        check("review skill", "UNKNOWN", f"check failed: {e}")

    # 2 + 3. board runs and blocked tasks (read-only, waits up to 20 s for a writer)
    repos = set()
    try:
        con = sqlite3.connect(f"file:{BOARD_DB}?mode=ro", uri=True, timeout=20)
        since = int(now - WINDOW_S)
        # failures on tasks since archived are settled, so they do not count
        rows = con.execute(
            "select r.profile, r.outcome, count(*), max(coalesce(r.error, r.summary, '')) from task_runs r "
            "left join tasks t on t.id = r.task_id "
            "where r.started_at > ? and r.outcome in ('crashed','spawn_failed') "
            "and coalesce(t.status, '') != 'archived' group by 1, 2", (since,)).fetchall()
        bad = []
        for profile, outcome, n, err in rows:
            limit = CRASH_RED if outcome == "crashed" else SPAWN_RED
            if n >= limit:
                bad.append(f"{profile}: {n} {outcome} in 2 h (e.g. {str(err)[:140]})")
        total = sum(r[2] for r in rows)
        check("worker failures", "RED" if bad else "GREEN",
              "; ".join(bad) if bad else f"{total} crash/spawn failures in 2 h, none over the limit")
        blocked = con.execute("select count(*) from tasks where status = 'blocked'").fetchone()[0]
        check("blocked tasks", "AMBER" if blocked > BLOCKED_AMBER else "GREEN", f"{blocked} blocked")
        for (p,) in con.execute("select distinct workspace_path from tasks where workspace_path like '%/.worktrees/%'"):
            repos.add(p.split("/.worktrees/")[0])
        con.close()
    except Exception as e:  # noqa: BLE001
        check("worker failures", "UNKNOWN", f"board read failed: {e}")
        check("blocked tasks", "UNKNOWN", "board read failed")

    # 4. stale index.lock in board repos
    try:
        stale = []
        git_procs = subprocess.run(["pgrep", "-fl", "git"], capture_output=True, text=True).stdout
        for r in sorted(repos):
            lock = os.path.join(r, ".git", "index.lock")
            if os.path.isfile(lock) and now - os.path.getmtime(lock) > 86400 and r not in git_procs:
                age_d = (now - os.path.getmtime(lock)) / 86400
                stale.append(f"{lock} ({age_d:.0f} d old)")
        check("git locks", "AMBER" if stale else "GREEN",
              "; ".join(stale) if stale else f"no stale main-repo lock in {len(repos)} board repos")
    except Exception as e:  # noqa: BLE001
        check("git locks", "UNKNOWN", f"check failed: {e}")

    # 5. duplicate repacks on one store
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
        stores = {}
        for line in ps.splitlines():
            if "git pack-objects" in line and "/objects/pack/.tmp-" in line:
                store = line.split("/objects/pack/.tmp-")[0].split()[-1]
                stores[store] = stores.get(store, 0) + 1
        dup = [f"{s} x{n}" for s, n in stores.items() if n > 1]
        check("repacks", "AMBER" if dup else "GREEN", "; ".join(dup) if dup else f"{len(stores)} running, no duplicates")
    except Exception as e:  # noqa: BLE001
        check("repacks", "UNKNOWN", f"check failed: {e}")

    load = os.getloadavg()[0]
    order = {"RED": 3, "UNKNOWN": 2, "AMBER": 1, "GREEN": 0}
    worst = max((c["state"] for c in checks), key=order.get)
    summary = " | ".join(f"{c['check']}: {c['state']}" for c in checks)
    card = {
        "id": "hermes-health", "label": "Hermes health", "role": "Kanban board self-check, every 30 min",
        "static": True, "collected_at": now, "last_seen": int(now), "state": worst, "load_1m": round(load, 1),
        "checks": checks,
        "note": f"{worst} at {stamp}. {summary}. Load {load:.1f}.",
    }
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(card, f, indent=1)
    os.replace(tmp, OUT)

    # alert job: open while RED/UNKNOWN, close after observed recovery
    board_failed = False
    try:
        update_alert(JOBS, worst, checks, stamp, summary)
    except Exception as e:  # noqa: BLE001
        board_failed = True
        log(f"jobs.json update failed: {e}")

    log(f"{worst}: {summary}")
    print(card["note"])
    raise SystemExit(0 if worst in ("GREEN", "AMBER") and not board_failed else 1)

if __name__ == "__main__":
    main()
