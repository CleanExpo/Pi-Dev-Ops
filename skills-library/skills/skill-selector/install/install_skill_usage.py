#!/usr/bin/env python3
"""Install, remove or check the Skill-usage telemetry hook (UNI-3579 Phase 1, PR-A).

  install_skill_usage.py                 same as --check
  install_skill_usage.py --check         static check only: three marked entries present,
                                         hook path under $HOME/.claude, hook sha256 equal to
                                         the newest `installed` event. No model call. The only
                                         mode bootstrap.sh may call (with `|| warn`).
  install_skill_usage.py --check --live  headless canary: `claude -p --max-turns 1` with stdin
                                         closed and a hard 90 s limit; looks for that session's
                                         `session` event. Never called from bootstrap.
  install_skill_usage.py --apply         probe, then write three marked entries
  install_skill_usage.py --remove        delete only entries carrying the marker

Exit codes: 0 ok / installed / seen, 1 not installed / not seen, 2 cannot run or
refused, 3 settings.json changed under us (nothing written).

Safety (spec §19a):
- The hook is registered only from the installed ~/.claude tree; any hook path that does
  not resolve inside $HOME/.claude is refused.
- settings.json is hashed when read and again just before os.replace; a change aborts
  with no write. A small window between the second hash and os.replace remains.
- The backup and the new file keep the original file mode. Remove never restores a
  backup; it deletes only marked entries.
- Output shows only the hook keys, never env or any other settings value.

Live install on a machine is founder decision 2; this script does not run itself.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "hooks", "lib"))
import hook_entry  # noqa: E402  the one home rule (UNI-3643)

MARKER = "skill-usage-telemetry"
EVENTS = ("PostToolUse", "PostToolUseFailure", "SessionStart")
MATCHERS = {"PostToolUse": "Skill", "PostToolUseFailure": "Skill", "SessionStart": None}
HOOK_REL = os.path.join("skills", "skill-selector", "hooks", "skill_usage.mjs")
TIMEOUT_S = 2
LIVE_LIMIT_S = 90
# One probe is a node start and one log line. This limit only has to end a hook that never will:
# a loaded runner has taken more than 10 s over a healthy one (UNI-3769). Every run_hook caller
# reports subprocess.TimeoutExpired as its own refusal or failure.
PROBE_LIMIT_S = 60


def home():
    return str(hook_entry.home())  # read at each call: a test may move the home after import


def claude_dir():
    return os.path.join(home(), ".claude")


def settings_path():
    return os.path.join(claude_dir(), "settings.json")


def state_dir():
    return os.path.join(home(), ".local", "state", "skill-usage")


def sha256_file(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def inside_claude(p):
    root = os.path.realpath(claude_dir())
    real = os.path.realpath(p)
    return real.startswith(root + os.sep)


def command_for(hook):
    node = shutil.which("node") or "node"
    return f'"{node}" "{hook}" # {MARKER}'


# Ownership is one rule with one owner, decided by equality, never by pattern: a hook
# object is ours only when it sits under one of the three managed events and its command
# is `"<node>" "<path>" # <marker>` where <path> resolves to the same file as this HOME's
# installed hook ($HOME/.claude/skills/skill-selector/hooks/skill_usage.mjs). A substring
# rule and then a suffix rule each owned someone else's hook (review rounds 1 and 2).
CMD_RE = re.compile(r'^"([^"]+)" "([^"]+)" # ' + re.escape(MARKER) + r"$")


def managed_hook():
    return os.path.realpath(os.path.join(claude_dir(), HOOK_REL))


def owns(h):
    if not isinstance(h, dict) or not isinstance(h.get("command"), str):
        return False
    m = CMD_RE.match(h["command"])
    return bool(m) and os.path.realpath(m.group(2)) == managed_hook()


def is_marked(entry):
    """True when the entry holds at least one hook object this installer owns."""
    return any(owns(h) for h in (entry or {}).get("hooks", []) or [])


def strip_owned(entries):
    """Remove only owned hook objects. An entry is dropped only when nothing else is left in it."""
    kept = []
    for e in entries or []:
        if not isinstance(e, dict) or not is_marked(e):
            kept.append(e)
            continue
        rest = [h for h in e.get("hooks", []) or [] if not owns(h)]
        if rest:
            kept.append({**e, "hooks": rest})
    return kept


def marked_commands(settings):
    """Owned entries per event, as whole entries, for an exact comparison with entry_for()."""
    out = {}
    for ev in EVENTS:
        for entry in (settings.get("hooks") or {}).get(ev, []) or []:
            if isinstance(entry, dict) and is_marked(entry):
                out.setdefault(ev, []).append(entry)
    return out


def installed_ok(data, hook):
    """Every event holds exactly one owned entry, equal to entry_for() as a whole."""
    have = marked_commands(data)
    return [ev for ev in EVENTS if have.get(ev) != [entry_for(ev, hook)]]


def install_recorded(hook):
    sha = sha256_file(hook)[:12]
    installs = [r for r in log_records() if r.get("event") == "installed"]
    return sha, bool(installs) and installs[-1].get("hook") == sha


def entry_for(ev, hook):
    e = {"hooks": [{"type": "command", "command": command_for(hook), "timeout": TIMEOUT_S}]}
    if MATCHERS[ev]:
        e = {"matcher": MATCHERS[ev], **e}
    return e


def read_settings():
    p = settings_path()
    with open(p, "rb") as f:
        raw = f.read()
    data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("settings.json is not an object")
    return raw, data


def write_settings(raw_before, data, before_replace=None):
    """Atomic write keeping the file mode; abort if the file changed since it was read."""
    p = settings_path()
    mode = os.stat(p).st_mode & 0o777
    backup = f"{p}.bak-{MARKER}-{time.strftime('%Y%m%dT%H%M%S')}"
    with open(backup, "wb") as f:
        f.write(raw_before)
    os.chmod(backup, mode)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".settings.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(tmp, mode)
        if before_replace:
            before_replace()
        with open(p, "rb") as f:
            now = f.read()
        if hashlib.sha256(now).digest() != hashlib.sha256(raw_before).digest():
            os.unlink(tmp)
            os.unlink(backup)
            return False
        os.replace(tmp, p)
        return True
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def print_hook_diff(before, after):
    b = {ev: (before.get("hooks") or {}).get(ev) for ev in EVENTS}
    a = {ev: (after.get("hooks") or {}).get(ev) for ev in EVENTS}
    for ev in EVENTS:
        if b[ev] != a[ev]:
            print(f"hooks.{ev}: {len(b[ev] or [])} -> {len(a[ev] or [])} entries")


def run_hook(hook, event, session_id):
    payload = json.dumps({"hook_event_name": event, "session_id": session_id, "cwd": home()})
    node = shutil.which("node") or "node"
    r = subprocess.run([node, hook], input=payload, text=True, capture_output=True, timeout=PROBE_LIMIT_S,
                       env={"HOME": home(), "PATH": os.environ.get("PATH", "")})
    return r.returncode == 0


def log_records():
    d = state_dir()
    out = []
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(d, name), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def resolve_hook(arg):
    hook = os.path.abspath(arg) if arg else os.path.join(claude_dir(), HOOK_REL)
    if not inside_claude(hook):
        print(f"refused: hook path is not inside $HOME/.claude", file=sys.stderr)
        return None
    if not os.path.isfile(hook):
        print("refused: hook file not found in the installed ~/.claude tree", file=sys.stderr)
        return None
    return os.path.realpath(hook)


def cmd_apply(hook, before_replace=None):
    try:
        raw, data = read_settings()
    except (OSError, ValueError):
        print("cannot read settings.json", file=sys.stderr)
        return 2
    missing = installed_ok(data, hook)
    if not missing:
        if install_recorded(hook)[1]:
            print("already installed; nothing to do")
            return 0
        return record_install(hook)
    probe_id = f"install-probe-{uuid.uuid4().hex[:12]}"
    try:
        ran = run_hook(hook, "InstallProbe", probe_id)
    except subprocess.TimeoutExpired:
        print(f"refused: dry probe did not finish within {PROBE_LIMIT_S} s; nothing written", file=sys.stderr)
        return 2
    if not ran or not any(
            r.get("event") == "install_probe" and r.get("session_id") == probe_id for r in log_records()):
        print("refused: dry probe did not append an install_probe line", file=sys.stderr)
        return 2
    before = json.loads(json.dumps(data))
    hooks = data.setdefault("hooks", {})
    for ev in EVENTS:
        hooks[ev] = strip_owned(hooks.get(ev)) + [entry_for(ev, hook)]
    if not write_settings(raw, data, before_replace):
        print("aborted: settings.json changed while installing; nothing written", file=sys.stderr)
        return 3
    print_hook_diff(before, data)
    return record_install(hook)


def record_install(hook):
    """Append the `installed` event and prove it landed; a missing record is a failed install."""
    try:
        run_hook(hook, "Installed", f"installed-{uuid.uuid4().hex[:12]}")
    except subprocess.TimeoutExpired:
        print("failed: hook entries are in settings.json but the installed-event probe did not finish "
              f"within {PROBE_LIMIT_S} s; run --apply again", file=sys.stderr)
        return 2
    if not install_recorded(hook)[1]:
        print("failed: settings written but no installed event was recorded", file=sys.stderr)
        return 2
    print("installed")
    return 0


def cmd_remove(before_replace=None):
    try:
        raw, data = read_settings()
    except (OSError, ValueError):
        print("cannot read settings.json", file=sys.stderr)
        return 2
    before = json.loads(json.dumps(data))
    hooks = data.get("hooks") or {}
    changed = False
    for ev in EVENTS:
        if ev not in hooks:
            continue
        entries = hooks.get(ev) or []
        kept = strip_owned(entries)
        if kept != entries:
            changed = True
            if kept:
                hooks[ev] = kept
            else:
                del hooks[ev]
    if not changed:
        print("not installed; nothing to remove")
        return 0
    if not write_settings(raw, data, before_replace):
        print("aborted: settings.json changed while removing; nothing written", file=sys.stderr)
        return 3
    print_hook_diff(before, data)
    print("removed")
    return 0


def cmd_check_static(hook):
    try:
        _, data = read_settings()
    except (OSError, ValueError):
        print("cannot read settings.json", file=sys.stderr)
        return 2
    missing = installed_ok(data, hook)
    if missing:
        print("not installed: " + ", ".join(missing))
        return 1
    sha, ok = install_recorded(hook)
    if not ok:
        print(f"installed entries present, but hook sha {sha} does not match the last install record")
        return 1
    print(f"installed; hook sha {sha}")
    return 0


def cmd_check_live(hook):
    rc = cmd_check_static(hook)
    if rc != 0:
        return rc
    claude = os.environ.get("SKILL_USAGE_CLAUDE") or shutil.which("claude")
    if not claude:
        print("cannot run: claude CLI not found", file=sys.stderr)
        return 2
    work = tempfile.mkdtemp(prefix="skill-usage-live-")
    try:
        r = subprocess.run([claude, "-p", "--max-turns", "1", "--output-format", "json", "Reply with OK."],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=LIVE_LIMIT_S, cwd=work)
    except subprocess.TimeoutExpired:
        print(f"cannot run: live canary exceeded {LIVE_LIMIT_S} s", file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if r.returncode != 0:
        print("cannot run: claude -p failed (login or quota)", file=sys.stderr)
        return 2
    try:
        sid = json.loads(r.stdout).get("session_id")
    except ValueError:
        sid = None
    if not isinstance(sid, str):
        print("cannot run: no session id in the canary output", file=sys.stderr)
        return 2
    try:
        run_hook(hook, "InstallProbe", sid)
    except subprocess.TimeoutExpired:
        print(f"cannot run: hook probe did not finish within {PROBE_LIMIT_S} s", file=sys.stderr)
        return 2
    seen = any(x.get("event") == "session" and x.get("session_id") == sid for x in log_records())
    print("live canary seen" if seen else "live canary NOT seen")
    return 0 if seen else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true")
    g.add_argument("--remove", action="store_true")
    g.add_argument("--check", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--hook", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.live and not a.check:
        ap.error("--live needs --check")
    if a.remove:
        return cmd_remove()
    hook = resolve_hook(a.hook)
    if hook is None:
        return 2
    if a.apply:
        return cmd_apply(hook)
    return cmd_check_live(hook) if a.live else cmd_check_static(hook)


if __name__ == "__main__":
    sys.exit(main())
