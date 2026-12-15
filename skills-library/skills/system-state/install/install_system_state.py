#!/usr/bin/env python3
"""Idempotently register the system-state SessionStart hook in ~/.claude/settings.json.

The hook runs system_state.py --hook, which writes ~/.claude/SYSTEM_STATE.md and prints one
line telling the agent to read it. settings.json is gitignored and never syncs, so
bootstrap.sh runs this on every machine.

    python3 install_system_state.py [--settings PATH]

Safe to re-run: when a SessionStart hook already runs system_state.py nothing is written.
Before any change the current settings.json is copied to settings.json.bak-system-state-<ts>.
An unparseable settings.json is refused and left untouched.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "lib"))
from hook_entry import home as user_home  # noqa: E402  the one home rule (UNI-3643)

HOME = str(user_home())
MARKER = "skills/system-state/scripts/system_state.py"
SCRIPT = os.path.join(HOME, ".claude", MARKER)
TIMEOUT = 60  # seconds; the generator's own per-command limit is 20 s and readers run in parallel


def hook_entry() -> dict:
    return {"hooks": [{"type": "command",
                       "command": '/usr/bin/env python3 "%s" --hook' % SCRIPT,
                       "timeout": TIMEOUT,
                       "statusMessage": "Writing SYSTEM_STATE.md"}]}


def present(settings: dict) -> bool:
    for group in (settings.get("hooks") or {}).get("SessionStart") or []:
        for h in (group or {}).get("hooks") or []:
            if MARKER in str(h.get("command", "")) + " ".join(map(str, h.get("args") or [])):
                return True
    return False


def install(path: Path) -> int:
    path = Path(path)
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            print("system-state: %s is not valid JSON (%s); refusing to touch it" % (path, e),
                  file=sys.stderr)
            return 1
        if not isinstance(settings, dict):
            print("system-state: %s is not a JSON object; refusing" % path, file=sys.stderr)
            return 1
    else:
        settings = {}
    if present(settings):
        print("system-state: SessionStart hook already installed in %s" % path)
        return 0
    if path.exists():
        backup = path.with_name("%s.bak-system-state-%s" % (path.name, time.strftime("%Y%m%d-%H%M%S")))
        shutil.copy2(path, backup)
        print("system-state: backup %s" % backup)
    hooks = settings.setdefault("hooks", {})
    hooks.setdefault("SessionStart", []).append(hook_entry())
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".settings-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    print("system-state: SessionStart hook added to %s" % path)
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--settings", default=os.path.join(HOME, ".claude", "settings.json"))
    sys.exit(install(Path(ap.parse_args().settings)))
