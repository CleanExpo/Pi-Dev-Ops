#!/usr/bin/env python3
"""Nexus Mesh heartbeat — each fleet node runs this to publish its live state.

Spec: docs/superpowers/specs/2026-06-11-nexus-mesh-design.md

Zero third-party deps (urllib only), cross-platform (macOS + Windows + Linux).
Collects {host, os, tailnet_ip, cpu, mem, load, agent runtimes, running agent
sessions} and POSTs to the Pi-CEO Railway endpoint, which writes Supabase with
the service-role key. Machines never hold the Supabase key — only PI_CEO_API_KEY.

Run once (cron/launchd/Task Scheduler) or as a loop daemon:
    python3 heartbeat.py            # one shot
    python3 heartbeat.py --loop     # every HEARTBEAT_INTERVAL seconds
    python3 heartbeat.py --print    # collect + print, no network (debug)
"""
from __future__ import annotations

import json
import ipaddress
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from env_file import from_env_file as _from_env_file, resolve_key  # noqa: E402  (RA-7905)
from node_health import runner_down  # noqa: E402
from agent_scan import scan_agent_processes  # noqa: E402
import runner_report  # noqa: E402  (fleet version gate, 08/11/2026)
import probe_group  # noqa: E402  (no orphaned probes, 11/12/2026)


PI_CEO_API_URL = (os.environ.get("PI_CEO_API_URL") or _from_env_file("PI_CEO_API_URL")
                  or "https://pi-dev-ops-production.up.railway.app")
PI_CEO_API_KEY = resolve_key("PI_CEO_API_KEY")
INTERVAL = int(os.environ.get("HEARTBEAT_INTERVAL", "20"))
AGENT_RUNTIMES = ("claude", "codex", "cursor-agent", "pi", "hermes")
# Breadcrumb the mesh runner writes with its live task; kept in sync via env.
MESH_RUNNER_STATE = os.environ.get(
    "MESH_RUNNER_STATE", os.path.expanduser("~/.claude/mesh-runner-state.json"))


def runner_breadcrumb() -> dict:
    """Read the mesh runner's live task breadcrumb, if fresh (≤120s). Lets the
    heartbeat report current_task + state per agent so Mission Control shows what
    each agent is doing live. Best-effort — a missing/stale/bad file yields {}."""
    try:
        with open(MESH_RUNNER_STATE) as f:
            data = json.loads(f.read())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or time.time() - data.get("ts", 0) > 120:
        return {}
    return data


# Executables whose last probe timed out; each is skipped for the next call only,
# so a hung daemon is probed every other beat instead of every beat.
_SKIP_AFTER_TIMEOUT: set[str] = set()


def _run(cmd: list[str], timeout: int = 5) -> str:
    if sys.platform == "win32":
        try:
            return subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ).stdout.strip()
        except Exception:
            return ""
    return _run_posix(cmd, timeout)


def _run_posix(cmd: list[str], timeout: int) -> str:
    """Own process group, whole group killed on timeout (see probe_group.py)."""
    exe = cmd[0] if cmd else ""
    if exe in _SKIP_AFTER_TIMEOUT:
        _SKIP_AFTER_TIMEOUT.discard(exe)
        return ""
    try:
        return probe_group.run_in_own_group(cmd, timeout)
    except subprocess.TimeoutExpired:
        _SKIP_AFTER_TIMEOUT.add(exe)
    except Exception:
        pass
    return ""


def _resolved_tailscale_candidates() -> list[str]:
    """Return executable candidates without assuming a host-specific install."""
    candidates: list[str] = []
    explicit = os.environ.get("TAILSCALE_BIN", "").strip()
    discovered = shutil.which("tailscale")
    fallback = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    for candidate in (explicit, discovered, fallback):
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def tailnet_ip() -> str:
    for ts in _resolved_tailscale_candidates():
        out = _run([ts, "ip", "-4"])
        for line in out.splitlines():
            candidate = line.strip()
            try:
                parsed = ipaddress.ip_address(candidate)
            except ValueError:
                continue
            if parsed.version == 4:
                return candidate
    return ""


def _windows_cpu_mem() -> tuple[float | None, float | None]:
    script = (
        "$cpu=(Get-CimInstance Win32_Processor | "
        "Measure-Object -Property LoadPercentage -Average).Average;"
        "$os=Get-CimInstance Win32_OperatingSystem;"
        "@{cpu=$cpu;total=$os.TotalVisibleMemorySize;"
        "free=$os.FreePhysicalMemory}|ConvertTo-Json -Compress"
    )
    raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    try:
        metrics = json.loads(raw)
        if not isinstance(metrics, dict):
            return None, None
    except json.JSONDecodeError:
        return None, None
    try:
        cpu = round(float(metrics["cpu"]), 1)
    except (KeyError, TypeError, ValueError):
        cpu = None
    try:
        total = int(metrics["total"])
        free = int(metrics["free"])
        mem = round(100 * (1 - free / total), 1) if total else None
    except (KeyError, TypeError, ValueError):
        mem = None
    return cpu, mem


def cpu_mem_load() -> tuple[float | None, float | None, float | None]:
    """Best-effort CPU%, mem%, 1-min load — no psutil dependency."""
    load1 = None
    try:
        load1 = round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        pass
    cpu = mem = None
    sysname = platform.system()
    if sysname == "Darwin":
        # mem: pages free vs total
        vm = _run(["vm_stat"])
        try:
            pages = {}
            for line in vm.splitlines():
                if ":" in line:
                    k, _, v = line.partition(":")
                    pages[k.strip()] = int(v.strip().rstrip("."))
            free = pages.get("Pages free", 0) + pages.get("Pages inactive", 0)
            total = sum(pages.get(k, 0) for k in (
                "Pages free", "Pages active", "Pages inactive", "Pages speculative", "Pages wired down"))
            if total:
                mem = round(100 * (1 - free / total), 1)
        except Exception:
            pass
        ncpu = _run(["sysctl", "-n", "hw.ncpu"])
        if load1 is not None and ncpu.isdigit():
            cpu = round(min(100.0, 100 * load1 / int(ncpu)), 1)  # load-derived proxy
    elif sysname == "Linux":
        try:
            with open("/proc/meminfo") as f:
                mi = {l.split(":")[0]: int(l.split()[1]) for l in f if ":" in l}
            if mi.get("MemTotal"):
                mem = round(100 * (1 - mi.get("MemAvailable", 0) / mi["MemTotal"]), 1)
        except Exception:
            pass
        ncpu = os.cpu_count() or 1
        if load1 is not None:
            cpu = round(min(100.0, 100 * load1 / ncpu), 1)
    elif sysname == "Windows":
        cpu, mem = _windows_cpu_mem()
    return cpu, mem, load1


def runtimes_present() -> list[dict]:
    from shutil import which
    out = []
    for r in AGENT_RUNTIMES:
        path = which(r)
        out.append({"runtime": r, "present": bool(path)})
    return out


def running_agent_sessions() -> list[dict]:
    """Cheap proc scan for live agent processes → mesh_agents rows."""
    sessions: list[dict] = []
    if platform.system() in ("Darwin", "Linux"):
        sessions = scan_agent_processes(_run(["ps", "-axo", "pid=,command="], timeout=6),
                                        _run(["ps", "-axo", "pid=,comm="], timeout=6))
    # de-dup by runtime, cap noise
    seen, uniq = set(), []
    for s in sessions:
        if s["runtime"] not in seen:
            seen.add(s["runtime"]); uniq.append(s)
    # Enrich the runner's runtime with its live task so Mission Control shows it.
    # Only when actively on a task — an idle breadcrumb must not fabricate an agent.
    crumb = runner_breadcrumb()
    rt, task = crumb.get("runtime"), crumb.get("current_task")
    # session_id is the runner's per-claim run id: it makes mesh_agents.session_id
    # identify the run, not just the runtime, so an agent row joins to the work it
    # is doing. Absent (a non-runner agent, or an older runner) it stays None and
    # the server falls back to the runtime name exactly as before.
    if rt and task:
        for s in uniq:
            if s["runtime"] == rt:
                s["current_task"] = task
                s["session_id"] = crumb.get("session_id")
                s["state"] = crumb.get("state", "working")
                break
        else:
            uniq.append({"runtime": rt, "current_task": task,
                         "session_id": crumb.get("session_id"),
                         "state": crumb.get("state", "working")})
    return uniq


def node_status(agents: list, crumb: dict, down: bool = False) -> str:
    """A runner that stopped polling, then one that gated itself, say so above working/online (RA-7802)."""
    if down:
        return "runner-down"
    if crumb.get("state") in ("blocked", "quarantined", "stuck", "quota",
                              "outdated", "version-unknown", "hard_stop", "updating"):
        return crumb["state"]
    return "working" if agents else "online"


def node_version(crumb: dict) -> str | None:
    """The runner's commit, so the fleet view shows which code each node runs (RA-7802).
    Read at any age and labelled with it: a dead runner's last-known code is still a fact."""
    return runner_report.version_label(crumb)


def collect() -> dict:
    cpu, mem, load1 = cpu_mem_load()
    agents = running_agent_sessions()
    crumb = runner_breadcrumb()
    status = node_status(agents, crumb, runner_down(MESH_RUNNER_STATE, agents))
    return {
        "host": socket.gethostname().split(".")[0],
        "os": f"{platform.system()} {platform.release()}",
        "tailnet_ip": tailnet_ip(),
        "status": status,
        "cpu_pct": cpu,
        "mem_pct": mem,
        "load1": load1,
        "agent_runtimes": runtimes_present() + [runner_report.entry(MESH_RUNNER_STATE)],
        "version": node_version(runner_report.read(MESH_RUNNER_STATE)[1]),  # any age, not just fresh
        "agents": agents,
    }


def publish(payload: dict) -> tuple[bool, str]:
    url = f"{PI_CEO_API_URL.rstrip('/')}/api/mesh/heartbeat"
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Pi-CEO-Secret": PI_CEO_API_KEY})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return True, f"{r.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}"
    except Exception as e:
        return False, str(e)


def main() -> int:
    args = set(sys.argv[1:])
    if "--print" in args:
        print(json.dumps(collect(), indent=2))
        return 0
    if "--loop" in args:
        while True:
            ok, msg = publish(collect())
            print(json.dumps({"published": ok, "detail": msg, "ts": int(time.time())}))
            time.sleep(INTERVAL)
    ok, msg = publish(collect())
    print(json.dumps({"published": ok, "detail": msg}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
