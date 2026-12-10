#!/usr/bin/env python3
"""Check a command before it is handed to Phill to run on a named machine (UNI-3365).

    python3 check_handover_cmd.py --machine mini --file cmd.txt [--probe]
    python3 check_handover_cmd.py --machine macbook --render git-status repo=/Users/phillmcgurk/Pi-Dev-Ops

Why: commands handed to Phill failed repeatedly because they used `~` paths and never said which
machine they were for. He runs them on the Mac Mini (user phill-mac) while the folders live on the
MacBook (user phillmcgurk).

DESIGN (strategy S3, after four review rounds of kind K1: parsing other programs' grammar is open
ended). The checker does not understand git, gh or any shell. It accepts byte-exact TEMPLATES:

    GUARD && STEP (&& STEP)*          on ONE line, runs of spaces folded to one

  GUARD  the exact text  [ "$(hostname -s)" = <Host> ] &&  for the named machine, first.
  STEP   must equal one template in templates.json once its typed slots are filled. Slot values
         match a strict regex (SLOT_RE below). There is no option or flag handling: a word that is
         not in a template is refused. Absolute-path slots must sit under this machine's home or
         /Volumes, have no .. part, and with --probe must exist there.

Agents generate commands with --render instead of hand-writing them. Nothing in the command is run;
--probe only runs `test -e <path>` here, or over `ssh <alias>` for another machine.

Exit codes: 0 fine, 1 refused, 2 usage error (unknown machine, nothing to read), 3 UNKNOWN:
--probe could not reach the machine, so existence was not checked. 3 is never a pass.
"""
from __future__ import annotations

import argparse
import json
import posixpath
import re
import shlex
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USERS_PATH = re.compile(r"^/Users/([^/]+)(?:/|$)")
# A path is accepted only in the exact form --render writes (shlex.quote): bare, or single-quoted
# with spaces allowed inside and no quote, $, backtick or backslash.
ABS = r"/[A-Za-z0-9._@/-]+|'/[A-Za-z0-9._@ /-]+'"
SLOT_RE = {
    "repo": ABS, "path": ABS, "script": ABS,
    "ref": r"[A-Za-z0-9_](?:[A-Za-z0-9_/-]|\.(?!\.))*(?:[~^][0-9]{1,3})?",
    "pr": r"[0-9]{1,7}", "n": r"[0-9]{1,7}", "sha": r"[0-9a-f]{7,40}",
    "fields": r"[A-Za-z]+(?:,[A-Za-z]+)*", "slug": r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",
}
ABS_TYPES = ("repo", "path", "script")


def table() -> dict:
    return json.loads((ROOT / "machines.json").read_text(encoding="utf-8"))


def machines() -> dict:
    return {k: v for k, v in table().items() if not k.startswith("_")}


def templates() -> dict:
    return json.loads((ROOT / "templates.json").read_text(encoding="utf-8"))["templates"]


def step_templates() -> list:
    """Every single step; a composite template contributes each of its steps."""
    seen, out = set(), []
    for text in templates().values():
        for step in text.split(" && "):
            if step not in seen:
                seen.add(step)
                out.append(step)
    return out


def slot_type(slot: str) -> str:
    return slot.rstrip("0123456789")


def compile_step(text: str):
    parts = re.split(r"\{(\w+)\}", text)
    rx = "".join(re.escape(p) if i % 2 == 0 else f"(?P<{p}>{SLOT_RE[slot_type(p)]})"
                 for i, p in enumerate(parts))
    return re.compile(rx)


def match_step(step: str):
    """[(slot type, value)] for the first template the step equals, or None."""
    for text in step_templates():
        m = compile_step(text).fullmatch(step)
        if m:
            return [(slot_type(k), v[1:-1] if v.startswith("'") else v) for k, v in m.groupdict().items()]
    return None


def guard_prefix(host: str) -> str:
    return f'[ "$(hostname -s)" = {host} ] && '


class Ctx:
    def __init__(self, name, machine, guarded, steps, probe, this_host, ssh_cmd):
        self.name, self.machine, self.guarded, self.steps = name, machine, guarded, steps
        self.probe, self.this_host, self.ssh_cmd = probe, this_host, ssh_cmd
        self.matches = [match_step(s) for s in steps]

    def values(self, *types):
        return [v for m in self.matches if m for t, v in m if t in types]


def rule_host_guard(ctx):
    host = ctx.machine["hostname"]
    if not ctx.guarded:
        return [("REFUSED", f"the command must START with this exact host guard: {guard_prefix(host)}... "
                            f"so it stops on the wrong machine ({ctx.name} is {host}).")]
    if not ctx.steps:
        return [("REFUSED", "the host guard guards nothing: add a step after &&")]
    return []


def rule_template(ctx):
    out = []
    for step, m in zip(ctx.steps, ctx.matches):
        if m is None:
            hint = ""
            if "~" in step or "$HOME" in step:
                hint = (f" '~' and $HOME are a different folder on each machine: write the full path, "
                        f"for example {ctx.machine['home']}/...")
            out.append(("REFUSED", f"'{step}' is not one of the allowed command templates "
                                   f"({', '.join(sorted(templates()))}).{hint} Build it with --render."))
        else:
            bad = [v for t, v in m if t == "slug" and v not in table().get("_slugs", [])]
            out += [("REFUSED", f"'{v}' is not a known repo name (machines.json _slugs)") for v in bad]
    return out


def rule_home_prefix(ctx):
    out, home = [], ctx.machine["home"]
    for p in ctx.values(*ABS_TYPES):
        if ".." in p.split("/"):
            out.append(("REFUSED", f"{p} contains '..'; write the real absolute path."))
        elif not (p == home or p.startswith(home + "/") or p.startswith("/Volumes/")):
            m = USERS_PATH.match(posixpath.normpath(p))
            who = f" is under /Users/{m.group(1)}, but {ctx.name}'s user is {ctx.machine['user']}." if m \
                else " is outside this machine's home."
            out.append(("REFUSED", f"{p}{who} Use {home}/... or /Volumes/..."))
    return out


def _exists(ctx, path):
    """True, False, or None when the machine could not be asked."""
    if ctx.this_host == ctx.machine["hostname"]:
        return subprocess.run(["test", "-e", path]).returncode == 0
    alias = ctx.machine.get("ssh")
    if not alias and not ctx.ssh_cmd:
        return None
    cmd = (ctx.ssh_cmd or ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", alias]) + [
        "test", "-e", shlex.quote(path)]
    try:
        rc = subprocess.run(cmd, capture_output=True, timeout=30).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(rc)  # 255 and anything else: could not ask


def rule_exists(ctx):
    if not ctx.probe:
        return []
    out = []
    for p in ctx.values(*ABS_TYPES):
        found = _exists(ctx, p)
        if found is None:
            out.append(("UNKNOWN", f"UNKNOWN: could not reach {ctx.name} to check that {p} exists, "
                                   "so it was not checked. This is not a pass."))
        elif not found:
            out.append(("REFUSED", f"{p} does not exist on {ctx.name}."))
    return out


RULES = (("host_guard", rule_host_guard), ("template", rule_template),
         ("home_prefix", rule_home_prefix), ("exists", rule_exists))


def check(command, machine, probe=False, this_host=None, ssh_cmd=None):
    """Returns (exit code, [(kind, message)])."""
    known = machines()
    if machine not in known:
        return 2, [("REFUSED", f"unknown machine '{machine}'. Known: {', '.join(sorted(known))}")]
    if not command.strip():
        return 1, [("REFUSED", "the command is empty")]
    prefix = guard_prefix(known[machine]["hostname"])
    guarded = command.startswith(prefix)
    rest = re.sub(r" {2,}", " ", command[len(prefix):] if guarded else command)
    steps = rest.split(" && ") if rest else []
    here = this_host or socket.gethostname().split(".")[0]
    ctx = Ctx(machine, known[machine], guarded, steps, probe, here, ssh_cmd)
    msgs = [m for _, rule in RULES for m in rule(ctx)]
    if any(k == "REFUSED" for k, _ in msgs):
        return 1, msgs
    if any(k == "UNKNOWN" for k, _ in msgs):
        return 3, msgs
    return 0, msgs


def render(machine, name, values):
    """The exact guarded command for template `name`; a refused fill raises ValueError."""
    known = machines()
    text = templates().get(name)
    if machine not in known or text is None:
        raise ValueError(f"unknown machine or template ({name}); templates: {', '.join(sorted(templates()))}")

    def fill(m):
        slot = m.group(1)
        v = values.get(slot, values.get(slot_type(slot)))
        if v is None:
            raise ValueError(f"missing value for {slot}")
        return shlex.quote(v) if slot_type(slot) in ABS_TYPES else v

    cmd = guard_prefix(known[machine]["hostname"]) + re.sub(r"\{(\w+)\}", fill, text)
    code, msgs = check(cmd, machine)
    if code != 0:
        raise ValueError("; ".join(m for _, m in msgs))
    return cmd


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--machine", required=True, help="target machine name from machines.json")
    ap.add_argument("--file", help="read the command from this file (default: standard input)")
    ap.add_argument("--probe", action="store_true", help="also check each absolute path exists there")
    ap.add_argument("--render", nargs="+", metavar="TEMPLATE [slot=value ...]",
                    help="print the exact guarded command for a template instead of checking one")
    a = ap.parse_args(argv)
    if a.render:
        try:
            vals = dict(kv.split("=", 1) for kv in a.render[1:])
            print(render(a.machine, a.render[0], vals))
        except ValueError as exc:
            print(f"REFUSED: {exc}")
            return 1
        return 0
    try:
        command = Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.read()
    except OSError as exc:
        print(f"REFUSED: cannot read the command: {exc}")
        return 2
    if command.endswith("\n"):
        command = command[:-1]  # the one newline a file or pipe ends with; any other is refused
    code, msgs = check(command, a.machine, probe=a.probe)
    for kind, msg in msgs:
        print(msg if kind == "UNKNOWN" else f"REFUSED: {msg}")
    if code == 0:
        print(f"OK: fit to hand to Phill for {a.machine}")
    return code


if __name__ == "__main__":
    sys.exit(main())
