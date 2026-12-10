#!/usr/bin/env python3
"""PC worker board helper (Guardian, 26/10/2026). Run on the Mini, called by the PC over SSH.
Usage: pc-board.py claim RUNNER | done ID MSG | fail ID MSG | heartbeat RUNNER [ID] | stallcheck
A job is PC-runnable when status is 'todo' and it has 'pc_prompt', and assigned_to is PC or empty."""
import json, os, re, sys, time, shutil, datetime
from jobs_lock import update_jobs
B = os.environ.get("PC_BOARD_PATH", "/Volumes/Mini Mini 2T Storage/ops/jobs.json")
BAKD = os.path.join(os.path.dirname(B), ".board-bak")
def now(): return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M+10:00")
def edit(fn, recovery_ids=()):
    out = None
    def mutate(d):
        nonlocal out
        out = fn(d)
        if out is None or not out.get("changed"):
            return False
        os.makedirs(BAKD, exist_ok=True)
        shutil.copy2(B, f"{BAKD}/jobs.json.bak-{time.time_ns()}")
        return True
    update_jobs(B, mutate, recovery_ids=recovery_ids)
    return out
def find(d, i): return next((j for j in d["jobs"] if j["id"] == i), None)
# Phill 28/10/2026 18:23 HARD RULE: no claim without a Linear issue. A job needs 'linear' (or 'issue') = UNI-NNNN.
# Backlog-filler jobs (filler_key, local-only, no push) are exempt.
LINEAR_RE = re.compile(r"\bUNI-\d+\b")
def has_linear(j): return bool(j.get("filler_key")) or bool(LINEAR_RE.search(str(j.get("linear") or j.get("issue") or "")))
# Backlog filler (26/10/2026): when no PC job is queued, create the next safe job from a rotating list.
# Phill 26/10 10:00: focus on 5 projects only; CARSI/RestoreAssist/DR/ATO fillers parked.
PC_REPOS = [("ug-main","Unite-Group"),("synthex-main","Synthex")]
PC_TASKS = [("TESTS","run the unit test suite, then fix failing tests (or the code they expose) locally on the branch; report before/after pass counts"),
            ("LINT","run the linter and type check, fix errors that are safe to fix without behaviour change; report before/after counts"),
            ("DEPS","write a dependency report: outdated, deprecated and vulnerable packages (npm/pnpm audit or equivalent, no installs from new sources), with a safe upgrade plan; do not change lockfiles")]
PC_FILLER = [(r, n, t, p) for t, p in PC_TASKS for r, n in PC_REPOS]
TASK_SUFFIX = re.compile(r"-(TESTS|LINT|DEPS|DEPWARN)$")
def job_key(j):
    if j.get("filler_key"): return j["filler_key"]
    m = TASK_SUFFIX.search(j.get("id", ""))
    return f"{j.get('repo')}:{'DEPS' if m.group(1) == 'DEPWARN' else m.group(1)}" if m and j.get("repo") else None
def filler(d):
    f = d.setdefault("pc_filler", {"next": 0})
    cutoff = (datetime.datetime.now() - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")
    for k in range(len(PC_FILLER)):
        i = (f.get("next", 0) + k) % len(PC_FILLER); repo, name, t, prompt = PC_FILLER[i]
        key = f"{repo}:{t}"
        # M-PC-FILLER-DEDUP (26/10): hand-queued jobs carry no filler_key, so match them by repo + id suffix too,
        # and treat review/parked as taken: the same task already waits for a person.
        if any(job_key(j) == key and (j.get("status") in ("todo","doing","review","parked") or j.get("created","") >= cutoff) for j in d["jobs"]): continue
        if any(j.get("repo") == repo and j.get("status") in ("todo","doing") for j in d["jobs"]): continue
        stamp = datetime.datetime.now().strftime("%Y%m%d%H%M")
        j = {"id": f"PC-AUTO-{repo.split('-')[0].upper()}-{t}-{stamp}", "title": f"{name}: auto {t.lower()} pass (backlog filler)",
             "owner": "PC", "assigned_to": "PC", "priority": "P3", "created": now(), "updated": now(), "status": "todo", "blocker": "",
             "repo": repo, "pc_branch": f"pc/auto-{repo.split('-')[0]}-{t.lower()}-{stamp}", "filler_key": key,
             "pc_prompt": f"{name} repo: {prompt}. Keep changes small, commit on the branch only, write PC-REPORT.md."}
        d["jobs"].append(j); f["next"] = (i + 1) % len(PC_FILLER); return j
    return None
def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a:
        raise SystemExit("usage: pc-board.py claim|done|fail|heartbeat|stallcheck ...")
    if a[0] == "claim":
        def f(d):
            pri = {"P0":0,"P1":1,"P2":2,"P3":3}
            c = [j for j in d["jobs"] if j.get("status") == "todo" and j.get("pc_prompt")
                 and j.get("assigned_to", "PC") in ("PC", "", None) and has_linear(j)]
            if any(j.get("status") == "doing" and j.get("assigned_to") == "PC" and j.get("pc_prompt") for j in d["jobs"]):
                return {"changed": False, "job": None, "why": "PC already has a job doing"}
            if not c:
                fj = filler(d)
                if fj: c = [fj]
            st = d.setdefault("pc_idle", {"empty_claims": 0})
            if not c:
                st["empty_claims"] = st.get("empty_claims", 0) + 1; st["last_empty"] = now()
                if st["empty_claims"] >= 3:
                    s = find(d, "W-PC-IDLE")
                    if not s: s = {"id": "W-PC-IDLE", "created": now()}; d["jobs"].append(s)
                    if s.get("status") != "open":
                        s.update(title=f"ALERT: PC worker idle, {st['empty_claims']} empty claims in a row", owner="Guardian watcher",
                                 priority="P1", status="open", updated=now(), blocker="Queue PC jobs (see SHARED-KNOWLEDGE QUEUE WORK FOR THE PC) or check PC_FILLER templates in pc-board.py")
                return {"changed": True, "job": None}
            st["empty_claims"] = 0
            s = find(d, "W-PC-IDLE")
            if s and s.get("status") == "open": s.update(status="done", updated=now(), note="PC claimed a job again")
            c.sort(key=lambda j: (pri.get(j.get("priority"), 9), j.get("created", "")))
            j = c[0]; j.update(status="doing", assigned_to="PC", owner="PC", updated=now(), heartbeat=now(), claimed_by=a[1])
            return {"changed": True, "job": j}
        print(json.dumps(edit(f, recovery_ids=("W-PC-IDLE",))))
    elif a[0] in ("done", "fail"):
        def f(d):
            j = find(d, a[1]); j.update(status="review" if a[0] == "done" else "failed", updated=now(), heartbeat=now(), result=a[2][:400])
            return {"changed": True}
        edit(f); print("ok")
    elif a[0] == "heartbeat":
        def f(d):
            w = d.setdefault("workers", {}); w[a[1]] = {"heartbeat": now(), "ts": int(time.time()), "job": a[2] if len(a) > 2 else None}
            if len(a) > 2 and find(d, a[2]): find(d, a[2])["heartbeat"] = now()
            s = find(d, "W-PC-STALL")
            if s and s.get("status") == "open": s.update(status="done", updated=now(), note="PC heartbeat back")
            return {"changed": True}
        edit(f, recovery_ids=("W-PC-STALL",)); print("ok")
    elif a[0] == "stallcheck":
        def f(d):
            w = d.get("workers", {}).get("PC")
            if not w or time.time() - w["ts"] < 1800: return {"changed": False}
            s = find(d, "W-PC-STALL")
            if s and s.get("status") == "open": return {"changed": False}
            if not s: s = {"id": "W-PC-STALL", "created": now()}; d["jobs"].append(s)
            s.update(title=f"ALERT: PC worker has no heartbeat since {w['heartbeat']} (30+ min)", owner="Guardian watcher",
                     priority="P1", status="open", updated=now(), blocker="Check PC task PC-Board-Worker and D:/pc-handoff/worker/worker.log")
            return {"changed": True}
        print(edit(f))

if __name__ == "__main__":
    main()
