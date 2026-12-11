#!/usr/bin/env python3
"""Write ~/.claude/SYSTEM_STATE.md: where we are, what is in flight, what is blocked.

Every section is read from a live source at generation time and stamped with the time it
was read. A source that cannot be read prints `UNAVAILABLE: <reason>`; an empty list is
only ever printed as an explicit "None" after a successful read. A failed read must never
look like an empty successful one.

    python3 system_state.py                 # write ~/.claude/SYSTEM_STATE.md
    python3 system_state.py --stdout        # print instead of writing
    python3 system_state.py --hook          # SessionStart: write, then print one context line

Exit 0 only when the file was written (or printed with --stdout). Stdlib only. Every
command runs with a timeout, so a dead Mini or network cannot hang session start.
Never prints environment variables or tokens; third-party text passes through redact().
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

CHECKLIST = ("1) read SYSTEM_STATE.md (where we are, what's in flight, WIP limits), "
             "2) read the skills index/AGENTS.md, 3) read the lessons file, "
             "4) check the blocked queue, 5) then start the task.")
CMD_TIMEOUT = 20.0
PR_CAP = 25
BLOCKER_SHOW = 10
OPS_DEFAULT = "/Volumes/Mini Mini 2T Storage/ops"
WORK_ROOT_DEFAULT = "/Volumes/MacBook SSD EXT/agent-work"
SECRET = re.compile(
    r"(gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9_-]{10,}"
    r"|xox[abpr]-[A-Za-z0-9-]{10,}|Bearer\s+\S+"
    r"|\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|_KEY)[A-Z0-9_]*=\S+)")


def _run(cmd: list[str], timeout: float) -> tuple[int, str, str]:
    """(rc, stdout, stderr). rc -1 when the command could not start or timed out."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=max(1.0, timeout),
                           stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "timed out after %.0fs" % timeout
    except OSError as e:
        return -1, "", "could not run %s: %s" % (cmd[0], e.strerror or e)


RUN = _run  # tests replace this; every external command goes through it


def redact(s: str) -> str:
    return SECRET.sub("[redacted]", s or "")


def one_line(s: str, n: int = 200) -> str:
    s = redact(" ".join((s or "").split()))
    return s[:n] or "no output"


def now_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


class Unavailable(Exception):
    pass


def section(title: str, fn) -> tuple[str, str, list[str]]:
    """Run one reader. Any failure becomes UNAVAILABLE, never an empty body."""
    try:
        lines = fn()
        if not lines:
            raise Unavailable("reader returned nothing (treated as a failed read)")
    except Unavailable as e:
        lines = ["UNAVAILABLE: %s" % one_line(str(e), 300)]
    except Exception as e:  # a reader bug must not take the other sections down
        lines = ["UNAVAILABLE: %s: %s" % (type(e).__name__, one_line(str(e), 300))]
    return title, now_str(), lines


def run_json(cmd: list[str], timeout: float = CMD_TIMEOUT):
    rc, out, err = RUN(cmd, timeout)
    if rc != 0:
        raise Unavailable("`%s` exit %s: %s" % (" ".join(cmd[:3]), rc, one_line(err or out)))
    try:
        return json.loads(out)
    except ValueError:
        raise Unavailable("`%s` returned unparseable output: %s" % (" ".join(cmd[:3]), one_line(out, 80)))


def age(iso: str) -> str:
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return "?"
    h = (datetime.now(timezone.utc) - t).total_seconds() / 3600
    return "%.0fh" % h if h < 48 else "%.0fd" % (h / 24)


# ---------------------------------------------------------------- readers

def read_open_prs(owner: str) -> list[str]:
    prs = run_json(["gh", "search", "prs", "--author=@me", "--owner=%s" % owner, "--state=open",
                    "--json", "number,repository,title,isDraft,createdAt,url",
                    "--limit", str(PR_CAP + 1)])
    if not isinstance(prs, list):
        raise Unavailable("gh search returned %s, not a list" % type(prs).__name__)
    if not prs:
        return ["None open (gh search read OK)."]
    shown = prs[:PR_CAP]

    def view(pr):
        try:
            v = run_json(["gh", "pr", "view", pr["url"], "--json", "mergeStateStatus,headRefOid"])
            return v.get("mergeStateStatus") or "?", (v.get("headRefOid") or "?")[:7]
        except Unavailable as e:
            return "UNAVAILABLE (%s)" % one_line(str(e), 80), "?"

    with ThreadPoolExecutor(max_workers=8) as ex:
        details = list(ex.map(view, shown))
    lines = ["| PR | Title | Draft | Merge state | Head | Age |", "|---|---|---|---|---|---|"]
    for pr, (state, head) in zip(shown, details):
        repo = (pr.get("repository") or {}).get("nameWithOwner", "?")
        title = redact(pr.get("title", "")).replace("|", "/")[:90]
        lines.append("| %s#%s | %s | %s | %s | %s | %s |" % (
            repo, pr.get("number"), title, "yes" if pr.get("isDraft") else "no",
            state, head, age(pr.get("createdAt", ""))))
    if len(prs) > PR_CAP:
        lines.append("More than %d open; only the newest %d shown." % (PR_CAP, PR_CAP))
    return lines


def read_merged(owner: str, hours: int = 48) -> list[str]:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    prs = run_json(["gh", "search", "prs", "--author=@me", "--owner=%s" % owner, "--merged",
                    "--merged-at=>=%s" % since, "--json", "number,repository,title,closedAt",
                    "--limit", "50"])
    if not isinstance(prs, list):
        raise Unavailable("gh search returned %s, not a list" % type(prs).__name__)
    if not prs:
        return ["None merged since %s (gh search read OK)." % since]
    prs.sort(key=lambda p: p.get("closedAt", ""), reverse=True)
    return ["- %s#%s %s (merged %s)" % ((p.get("repository") or {}).get("nameWithOwner", "?"),
                                         p.get("number"), redact(p.get("title", ""))[:90],
                                         p.get("closedAt", "?")) for p in prs]


def machine_pattern(machine: str):
    m = machine.lower()
    if "macbook" in m or m in ("mac",):
        return re.compile(r"\bmac(book)?\b", re.I)
    if "mini" in m:
        return re.compile(r"\bmini\b", re.I)
    if m == "pc":
        return re.compile(r"\bpc\b", re.I)
    return re.compile(re.escape(machine), re.I)


def load_board(board_file: str | None, mini: str) -> tuple[dict, str]:
    """(jobs.json, where it was read from). Local when the Mini volume is mounted, else ssh."""
    if board_file:
        path = Path(board_file)
    else:
        ops = os.environ.get("SOT_OPS", OPS_DEFAULT)
        path = Path(ops) / "jobs.json"
        mounted = not ops.startswith("/Volumes/") or os.path.ismount("/".join(ops.split("/")[:3]))
        if not mounted:
            rc, out, err = RUN(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", mini,
                                "cat '%s'" % str(path).replace("'", "")], CMD_TIMEOUT)
            if rc != 0:
                raise Unavailable("ssh %s exit %s: %s" % (mini, rc, one_line(err)))
            try:
                return json.loads(out), "%s:%s" % (mini, path)
            except ValueError:
                raise Unavailable("board on %s is not valid JSON" % mini)
    try:
        return json.loads(path.read_text(encoding="utf-8")), str(path)
    except FileNotFoundError:
        raise Unavailable("%s not found" % path)
    except ValueError:
        raise Unavailable("%s is not valid JSON" % path)


def read_board(board_file: str | None, mini: str, machine: str, wip_limit: int) -> list[str]:
    data, where = load_board(board_file, mini)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise Unavailable("%s has no jobs list" % where)
    pat = machine_pattern(machine)
    count = lambda s: sum(1 for j in jobs if j.get("status") == s)
    mine = [j for j in jobs if j.get("status") == "doing"
            and pat.search("%s %s" % (j.get("claimed_by") or "", j.get("assigned_to") or ""))]
    over = len(mine) > wip_limit
    lines = ["Source: %s (board updated %s)" % (where, data.get("updated", "?")),
             "Whole board: %d doing, %d todo, %d blocked, %d review." % (
                 count("doing"), count("todo"), count("blocked"), count("review")),
             "**WIP for %s: %d/%d in progress%s**" % (
                 machine, len(mine), wip_limit,
                 " -- OVER LIMIT: finish or hand off before starting new work" if over else ""),
             "", "Doing on this machine:"]
    lines += ["- [%s] %s (claimed_by: %s)" % (j.get("id"), redact(j.get("title") or "")[:90],
                                             redact(str(j.get("claimed_by")))[:60]) for j in mine[:15]]
    if not mine:
        lines.append("- None (board read OK).")
    return lines


def find_ledger(claude_home: Path) -> Path:
    """The unite-loop-breaker ledger, located the way its own guard.py locates it:
    <home>/plugins/data/<plugin>-<marketplace>/unite-loop-ledger.json, from installed_plugins.json."""
    reg = claude_home / "plugins" / "installed_plugins.json"
    try:
        plugins = json.loads(reg.read_text()).get("plugins", {})
    except (OSError, ValueError) as e:
        raise Unavailable("cannot read %s: %s" % (reg, e))
    for key in plugins:
        name, _, mkt = key.partition("@")
        if name == "unite-loop-breaker" and mkt:
            return claude_home / "plugins" / "data" / ("%s-%s" % (name, mkt)) / "unite-loop-ledger.json"
    raise Unavailable("unite-loop-breaker is not in %s" % reg)


def read_blockers(ledger: str | None, claude_home: Path) -> list[str]:
    path = Path(ledger) if ledger else find_ledger(claude_home)
    try:
        d = json.loads(path.read_text())
    except FileNotFoundError:
        raise Unavailable("ledger %s not found" % path)
    except ValueError:
        raise Unavailable("ledger %s is not valid JSON" % path)
    attempts = d.get("attempts")
    if not isinstance(attempts, dict):
        raise Unavailable("ledger %s has no attempts map" % path)
    live = [r for r in attempts.values()
            if isinstance(r, dict) and not r.get("resolved") and r.get("fails", 0) >= 1]
    live.sort(key=lambda r: (-r.get("fails", 0), -r.get("last_ts", 0)))
    repeat = sum(1 for r in live if r.get("fails", 0) >= 2)
    lines = ["Source: %s" % path,
             "%d open, %d failed more than once. Repeating one unchanged is denied by the loop breaker." % (
                 len(live), repeat)]
    for r in live[:BLOCKER_SHOW]:
        last = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.get("last_ts", 0)))
        lines.append("- [%s] %s, fails=%d, last %s: `%s`" % (
            r.get("repo"), r.get("cls"), r.get("fails", 0), last,
            redact(" ".join((r.get("cmd") or "").split()))[:110].replace("`", "'")))
    if len(live) > BLOCKER_SHOW:
        lines.append("%d more: `python3 <loop-breaker>/scripts/guard.py report`." % (len(live) - BLOCKER_SHOW))
    return lines


def git_state(d: Path) -> str:
    rc, out, err = RUN(["git", "-C", str(d), "status", "--porcelain=v2", "--branch"], CMD_TIMEOUT)
    if rc != 0:
        return "| %s | UNAVAILABLE: %s | | |" % (d.name, one_line(err, 80))
    branch, upstream, ab, dirty = "?", None, None, False
    for line in out.splitlines():
        if line.startswith("# branch.head "):
            branch = line.split(" ", 2)[2]
        elif line.startswith("# branch.upstream "):
            upstream = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            ab = line.split(" ")[2:4]
        elif line and not line.startswith("#"):
            dirty = True
    if upstream is None:
        ahead = "not pushed (no upstream)"
    elif ab:
        ahead = "%s ahead, %s behind %s" % (ab[0].lstrip("+"), ab[1].lstrip("-"), upstream)
    else:
        ahead = "upstream %s gone" % upstream
    return "| %s | %s | %s | %s |" % (d.name, branch, ahead, "yes" if dirty else "no")


def read_worktrees(root: str) -> list[str]:
    base = Path(root)
    if not base.is_dir():
        raise Unavailable("%s is not mounted or not a directory" % root)
    dirs = sorted(p for p in base.iterdir() if p.is_dir() and (p / ".git").exists())
    if not dirs:
        return ["None: no git checkouts under %s (listing read OK)." % root]
    with ThreadPoolExecutor(max_workers=12) as ex:
        rows = list(ex.map(git_state, dirs))
    return ["%d checkouts under %s (ahead/behind against local refs; not fetched)." % (len(dirs), root),
            "", "| Folder | Branch | Upstream | Dirty |", "|---|---|---|---|", *rows]


def read_pointers(claude_home: Path) -> list[str]:
    lines = []
    for rel in ("skills/index.md", "AGENTS.md", "rules/lessons.md"):
        p = claude_home / rel
        try:
            mt = datetime.fromtimestamp(p.stat().st_mtime).astimezone().strftime("%Y-%m-%d %H:%M %Z")
            lines.append("- %s (modified %s)" % (p, mt))
        except OSError as e:
            lines.append("- %s UNAVAILABLE: %s" % (p, e.strerror or e))
    return lines


# ---------------------------------------------------------------- assembly

def parse_args(argv=None):
    home = Path(os.path.expanduser("~/.claude"))
    host = socket.gethostname().split(".")[0]
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(home / "SYSTEM_STATE.md"))
    ap.add_argument("--stdout", action="store_true", help="print instead of writing the file")
    ap.add_argument("--hook", action="store_true", help="SessionStart mode: write, then print one context line")
    ap.add_argument("--wip-limit", type=int, default=3)
    ap.add_argument("--machine", default="MacBook" if "macbook" in host.lower() else host)
    ap.add_argument("--owner", default="CleanExpo")
    ap.add_argument("--mini", default=os.environ.get("SOT_MINI", "mini"))
    ap.add_argument("--board-file", help="read jobs.json from this path instead of the Mini")
    ap.add_argument("--ledger", help="loop-breaker ledger path (default: located from installed_plugins.json)")
    ap.add_argument("--work-root", default=WORK_ROOT_DEFAULT)
    ap.add_argument("--claude-home", default=str(home))
    return ap.parse_args(argv)


def generate(a) -> str:
    home = Path(a.claude_home)
    readers = [
        ("Open PRs", lambda: read_open_prs(a.owner)),
        ("Merged in last 48h", lambda: read_merged(a.owner)),
        ("Board (in flight)", lambda: read_board(a.board_file, a.mini, a.machine, a.wip_limit)),
        ("Blocked queue", lambda: read_blockers(a.ledger, home)),
        ("Local work folders", lambda: read_worktrees(a.work_root)),
        ("Read next", lambda: read_pointers(home)),
    ]
    with ThreadPoolExecutor(max_workers=len(readers)) as ex:
        results = list(ex.map(lambda r: section(*r), readers))
    out = ["# SYSTEM_STATE",
           "",
           "Generated: %s. Machine: %s (%s). GENERATED FILE: never edit by hand; rerun "
           "`python3 ~/.claude/skills/system-state/scripts/system_state.py`." % (
               now_str(), socket.gethostname().split(".")[0], a.machine),
           "",
           "Session start, in order: " + CHECKLIST,
           ""]
    for title, read_at, lines in results:
        out += ["## %s" % title, "", "_Read %s._" % read_at, "", *lines, ""]
    return "\n".join(out)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".system-state-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv=None) -> int:
    a = parse_args(argv)
    text = generate(a)
    if a.stdout:
        sys.stdout.write(text)
        return 0
    try:
        write_atomic(Path(a.out), text)
    except OSError as e:
        print("system_state: could not write %s: %s" % (a.out, e), file=sys.stderr)
        return 1
    if a.hook:
        n = text.count("UNAVAILABLE")
        msg = ("Read %s now (generated %s, %s). It is step 1 of the session-start checklist: %s" % (
            a.out, now_str(), "%d UNAVAILABLE mark(s) inside" % n if n else "every source read", CHECKLIST))
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": msg}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
