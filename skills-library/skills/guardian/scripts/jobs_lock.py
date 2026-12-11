"""Shared writer protocol for ops/jobs.json (Guardian, stdlib only, python 3.9 ok).
Same lock pc-board.py takes: fcntl.flock(LOCK_EX) on <jobs.json>.lock. Every writer of jobs.json
(watchers, pc-board) must hold it across the whole read-modify-write, or rows are silently lost.
update_jobs(path, mutate): lock, load, mutate(d) -> truthy if changed, atomic write (mkstemp + os.replace)."""
import copy, fcntl, json, os, re, stat, subprocess, sys, tempfile, time
from contextlib import contextmanager

DONECTL = os.path.expanduser("~/.claude/skills/done-harness/scripts/donectl.py")
RECOVERY_ALERTS = frozenset(("W-PC-IDLE", "W-PC-STALL", "W-HERMES-HEALTH", "W-STORAGE-GUARD",
                            "W-ALERT-DELIVERY", "W-TYPESAFE-CAP-UNKNOWN", "W-SITE-UG", "W-SITE-GROW",
                            "W-SITE-CARDS", "W-SITE-SYNTHEX", "W-STRIPE-GROW-LINKS", "W-STRIPE-CARD-LINKS"))


def _recovery_alert(jid):
    return (jid in RECOVERY_ALERTS or
            re.fullmatch(r"W-PR-(?:LIST-[A-Za-z0-9_.-]+|[A-Za-z0-9_.-]+-[0-9]+)", jid) is not None or
            re.fullmatch(r"W-(?:DRIFT-LIVE-CLAUDE|MEMORY-BACKUP)-[A-Za-z0-9-]+", jid) is not None)


def _done_status(binding):
    """Observe existing evidence only. Board closure must never run delivery recipes."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run([sys.executable, DONECTL, "resume"], cwd=binding["repo_path"],
                            env=env, capture_output=True, text=True, timeout=15, check=True)
    return json.loads(result.stdout)


def _rows(data):
    rows = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError("board jobs must be a list")
    by_id = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError("board rows require a non-empty string id")
        if row["id"] in by_id:
            raise ValueError("duplicate board id: " + row["id"])
        by_id[row["id"]] = row
    return by_id


def _is_done(row):
    return str(row.get("status", "")).strip().casefold() == "done"


def _bound_state(jid, binding):
    if not (isinstance(binding, dict) and
            all(isinstance(binding.get(k), str) and binding[k]
                for k in ("repo_path", "work_id", "contract_digest")) and
            os.path.isabs(binding["repo_path"])):
        raise ValueError(f"{jid}: missing pinned delivery contract; keep review")
    try:
        receipt = _done_status(binding)
        state = receipt.get("state", {})
        matching = (receipt.get("work_id") == binding["work_id"] and
                    state.get("work_id") == binding["work_id"] and
                    state.get("contract_digest") == binding["contract_digest"] and
                    state.get("contract_status") == "LOCKED" and
                    os.path.realpath(state.get("identity", {}).get("git_root", "")) ==
                    os.path.realpath(binding["repo_path"]))
    except Exception as exc:
        raise ValueError(f"{jid}: delivery evidence unavailable ({type(exc).__name__}); keep review") from exc
    if not matching:
        raise ValueError(f"{jid}: original locked delivery contract does not match; keep review")
    return receipt, state


def validate_delivery_closures(before, after, recovery_ids=()):
    """Fail closed for new Done claims. Recovery IDs are exact, caller-owned alert IDs.

    A prior binding is immutable; registration observes the existing Done lock. This
    guards cooperating writers, not a process that can replace jobs.json directly.
    """
    old, new = _rows(before), _rows(after)
    for jid, previous in old.items():
        binding = previous.get("completion_contract")
        if binding is not None and (jid not in new or new[jid].get("completion_contract") != binding):
            raise ValueError(f"{jid}: pinned delivery contract cannot be removed or rebound")
    for jid, current in new.items():
        previous = old.get(jid)
        binding = current.get("completion_contract")
        newly_done = _is_done(current) and (previous is None or not _is_done(previous))
        if binding is not None and (previous is None or previous.get("completion_contract") is None):
            if newly_done:
                raise ValueError(f"{jid}: pin the original contract in a separate write before closing")
            _bound_state(jid, binding)
        if not newly_done:
            continue
        if previous is not None and binding is None and jid in recovery_ids and _recovery_alert(jid):
            continue
        if previous is None or previous.get("completion_contract") is None:
            raise ValueError(f"{jid}: no previously pinned delivery contract; keep review")
        receipt, state = _bound_state(jid, binding)
        last = receipt.get("last_verify") or {}
        matrix = last.get("matrix") or []
        required = [m for m in matrix if m.get("required", True)]
        if not (receipt.get("replayable") is True and
                state.get("verification_status") == "PASS" and
                state.get("criterion_evidence") == "PROVEN" and
                required and all(m.get("evidence") == "PROVEN" for m in required)):
            raise ValueError(f"{jid}: current delivery proof absent; keep review")


@contextmanager
def locked(jobs_path, timeout=60.0):
    deadline = time.time() + timeout
    with open(jobs_path + ".lock", "a") as lk:
        while True:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= deadline:
                    raise TimeoutError(f"could not lock {jobs_path}.lock within {timeout}s")
                time.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def update_jobs(jobs_path, mutate, timeout=60.0, *, recovery_ids=()):
    """Returns True if the file was rewritten. A raising mutate or unreadable jobs.json leaves the file as it was."""
    with locked(jobs_path, timeout):
        with open(jobs_path) as f:
            d = json.load(f)
        before = copy.deepcopy(d)
        if not mutate(d):
            return False
        validate_delivery_closures(before, d, recovery_ids)
        mode = stat.S_IMODE(os.stat(jobs_path).st_mode)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(jobs_path), prefix=".jobs-")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(d, f, indent=1)
                f.flush(); os.fsync(f.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, jobs_path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return True
