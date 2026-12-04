"""Prove this node can do a run before it claims one (RA-7802).

Each check returns "" when it passes or a short, fixed-shape problem. The
problems come from this module, never from agent output, so they are safe to
put in a heartbeat.

  run_log      — a run log opens here. Catches platform faults in the runner
                 itself: on Windows `os.O_NOFOLLOW` raised before any agent ran
                 (RA-7801), and every claim failed.
  agent_writes — the agent, started exactly as a real run starts it, writes a
                 file in a scratch worktree of the repo it builds in. Catches an
                 agent that cannot act: on 28/09 the Mini's new runtime folder
                 was never trusted by Claude Code, so the repo's permissions
                 were ignored and every run ended "no commits". An agent out of
                 quota (RA-7930) returns quota.problem(), which NodeHealth holds on.
"""
from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

import agent_sandbox
import claim_lifecycle
import left_running
import quota
import run_record

PROBE_PROMPT = ("Create a file named {name} in the current directory containing "
                "the single word ok. Do not do anything else. Do not commit.")
UNTRUSTED = "has not been trusted"
LOGIN_LOST = ("Please run /login", "OAuth session expired")  # RA-7955
AGENT_TIMEOUT = 300


def run_log() -> str:
    """A run log opens in a scratch directory on this machine."""
    scratch = Path(tempfile.mkdtemp(prefix="mesh-preflight-"))
    try:
        rec = run_record.RunRecord("00000000", scratch)
        opened = rec.path is not None
        rec.close()
        return "" if opened else "run log could not be opened"
    except Exception as exc:  # noqa: BLE001 — a crash here is what a real run would hit
        return f"run log raised {type(exc).__name__}"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def untrusted(repo_dir: Path, agent_cmd: str) -> str:
    """The hold reason for a workspace Claude Code has not trusted, and its fix."""
    return (f"agent workspace not trusted: re-run mesh/bootstrap.sh, "
            f"or run `{agent_cmd}` once in {repo_dir} and accept")


def signed_out(agent_cmd: str) -> str:
    """The hold reason for a login the agent no longer has, and its fix. Under 120
    characters: the fleet wall cuts a hold reason there."""
    return f"agent login expired or missing: run `{agent_cmd} auth login` on this machine"


def agent_writes(repo_dir: Path, agent_cmd: str,
                 run: Optional[Callable[..., subprocess.CompletedProcess]] = None) -> str:
    """The agent writes a file in a scratch worktree, and is not in an untrusted workspace.

    `run`, when given, stands in for both git and the agent (tests). By default the agent
    runs contained (agent_sandbox.run_contained): its whole process group is ended before
    the scratch worktree goes, and a group that cannot be emptied keeps the worktree and
    is recorded in left_running, which blocks self-update.
    """
    git = run or subprocess.run
    worktree = Path(tempfile.mkdtemp(prefix="mesh-preflight-wt-", dir=claim_lifecycle.temp_root())) / "wt"
    kept = False
    try:
        added = git(["git", "-C", str(repo_dir), "worktree", "add", "--detach", str(worktree), "HEAD"],
                    capture_output=True, text=True, check=False)
        if added.returncode != 0:
            return "scratch worktree could not be created"
        return _probe(worktree, repo_dir, agent_cmd, run or agent_sandbox.run_contained)
    except agent_sandbox.GroupSurvived as exc:
        kept = True
        left_running.track(SimpleNamespace(reaped=False, proc=SimpleNamespace(pid=exc.pgid), pgid=exc.pgid))
        return "agent left processes running; scratch worktree kept"
    except subprocess.TimeoutExpired as exc:
        # An untrusted agent drops its permissions and then hangs until the timeout
        # (the Mini, 30/09): name the cause it printed, not the timeout it caused.
        said = "".join(o.decode(errors="replace") if isinstance(o, bytes) else o
                       for o in (exc.stdout, exc.stderr) if o)
        return untrusted(repo_dir, agent_cmd) if UNTRUSTED in said else "agent timed out"
    except OSError:
        return "agent could not start"
    finally:
        if not kept:
            git(["git", "-C", str(repo_dir), "worktree", "remove", "--force", str(worktree)],
                capture_output=True, text=True, check=False)
            shutil.rmtree(worktree.parent, ignore_errors=True)


def _probe(worktree: Path, repo_dir: Path, agent_cmd: str,
           agent_run: Callable[..., subprocess.CompletedProcess]) -> str:
    """Ask the agent to write the probe file in `worktree`; "" when it did."""
    # A fresh name each time, proven absent first: a file the repo already
    # tracks, or one left by an earlier probe, must never pass for the agent's.
    probe = worktree / f"mesh-preflight-{uuid.uuid4().hex}.txt"
    if probe.exists():
        return "scratch worktree already holds the probe file"
    agent = agent_run(agent_sandbox.agent_argv(agent_cmd, PROBE_PROMPT.format(name=probe.name)),
                      cwd=str(worktree), env=agent_sandbox.agent_env(),
                      capture_output=True, text=True, check=False, timeout=AGENT_TIMEOUT)
    said = f"{agent.stdout or ''}{agent.stderr or ''}"
    if UNTRUSTED in said:
        return untrusted(repo_dir, agent_cmd)
    if agent.returncode != 0:  # RA-7930: an exhausted quota holds until its reset, named
        until = quota.quota_reset(said, time.time())
        if until is not None:
            return quota.problem(until)
        if any(words in said for words in LOGIN_LOST):  # RA-7955: not just "agent exited 1"
            return signed_out(agent_cmd)
        return f"agent exited {agent.returncode}"
    if not probe.is_file() or probe.read_text(errors="replace").strip().lower() != "ok":
        return "agent could not write a file"
    return ""


def runner_loads(mesh_dir: Path) -> str:
    """Every module in this checkout's mesh/ compiles, and runner.py imports.

    self_update runs a candidate commit's preflight.py in a fresh interpreter, so
    this is the only place the NEW runner code is loaded before the runner restarts
    onto it. Without it, a syntax error in runner.py passed (Codex round 4).
    """
    for module in sorted(mesh_dir.glob("*.py")):
        try:
            compile(module.read_text(encoding="utf-8"), str(module), "exec")  # no .pyc written
        except (SyntaxError, ValueError, OSError):
            return f"{module.name} does not compile"
    try:
        importlib.import_module("runner")
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — any failure to load is a failure to run
        return f"runner does not import: {type(exc).__name__}"
    return ""


def check(repo_dir: Path, agent_cmd: str) -> str:
    """Every preflight check, first problem wins."""
    return run_log() or agent_writes(repo_dir, agent_cmd)


if __name__ == "__main__":  # self_update runs a NEW commit's preflight this way
    problem = runner_loads(Path(__file__).resolve().parent) or check(Path(sys.argv[1]), sys.argv[2])
    print(problem or "ok")
    sys.exit(1 if problem else 0)
