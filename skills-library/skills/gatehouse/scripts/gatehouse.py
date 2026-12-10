#!/usr/bin/env python3
"""Gatehouse run-state helper. Keeps one run folder's state, ledger, heartbeat and status page.

Extracted from mcr.py, the helper of the RA-8100 run on the Mac Mini (DECISIONS.md D50,
merged as Pi-Dev-Ops PR 1026 on 16/11/2026). It is not a scheduler and adds nothing to
any production system: the run calls it by hand at each step boundary. Every write is
atomic (temp file, then rename).

  gatehouse.py [--dir RUN] init --run-id ID --ticket T --goal TEXT [--unit ID TITLE]...
               [--ceiling ISO] [--worktree PATH] [--branch NAME] [--base-sha SHA] [--owner TEXT]
  gatehouse.py [--dir RUN] phase PHASE [--status ALIVE|PROGRESSING|BLOCKED|FINISHED]
  gatehouse.py [--dir RUN] unit ID key=value [key=value ...] [--progress]
  gatehouse.py [--dir RUN] attempt ID
  gatehouse.py [--dir RUN] decide "<the one question for Phill>"
  gatehouse.py [--dir RUN] ledger ID "<digest>" "<evidence path>"
  gatehouse.py [--dir RUN] beat | render

RUN defaults to $GATEHOUSE_DIR, else the current folder.

Rules the state must obey on every save (one owner for each rule, checked here only):
  - every field has one type (text, whole number, true/false); anything else is refused;
  - attempts change only through `attempt`, and the budget (3) is fixed at init;
  - badges climb in order: local, then tested, then released, then live_verified;
  - a unit may be green only with a proof path;
  - attempts never exceed the budget; the attempt that would pass it marks the unit
    red and exits 3 (the stall rule: write the blocker, move on).
A state file that breaks a rule is refused on load as well as on save.

Exit codes: 0 ok, 2 usage or refused state, 3 attempt budget exhausted.
"""
from __future__ import annotations

import html
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

PACK = Path(__file__).resolve().parent.parent
TEMPLATES = PACK / "templates"
BADGES = ("local", "tested", "released", "live_verified")
STATUSES = ("ALIVE", "PROGRESSING", "BLOCKED", "FINISHED")
COLOURS = {
    "green": ("#1a7f37", "Done", "OK"),
    "yellow": ("#9a6700", "In progress", ".."),
    "red": ("#cf222e", "Blocked", "!!"),
    "grey": ("#6e7781", "Not started", "--"),
}
DEFAULT_UNITS = [
    ("U0", "Preflight: owner and lock check, sandbox worktree, baseline, model routing"),
    ("U1", "Read-only recon and the plan"),
    ("U2", "Independent judge or review of the plan"),
    ("U3", "Specification with acceptance checks"),
    ("U4", "Build, tests first"),
    ("U5", "Verify: acceptance checks, clean-context review, harness self-tests"),
    ("U6", "Status page"),
    ("U7", "Report and session handoff"),
]
COPIED_TEMPLATES = ("RUN-CONTRACT.md", "DECISIONS.md", "BUILD-BATON.md", "KNOWLEDGE.md", "MORNING-REPORT.md")


class Refused(Exception):
    """The state breaks a Gatehouse rule; nothing is written."""


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


RUN_TEXT = ("run_id", "ticket", "goal", "phase", "decision_for_phill", "last_checked", "last_real_progress",
            "launched", "hard_ceiling", "worktree", "branch", "base_sha")
UNIT_TEXT = ("asked", "delivered", "proof", "owner", "next")


def is_int(value: object) -> bool:
    return type(value) is int  # bool subclasses int; True is not a count


def problems(state: object) -> list[str]:
    """The one owner of the state's shape and of every rule between its fields.
    Allow-list: each field has one type; anything else is refused."""
    if not isinstance(state, dict):
        return ["state is not a JSON object"]
    found = [f"{key} is not text" for key in RUN_TEXT if not isinstance(state.get(key), str)]
    if state.get("status") not in STATUSES:
        found.append(f"run status {state.get('status')!r} is not one of {', '.join(STATUSES)}")
    units = state.get("units")
    if not isinstance(units, dict) or not units:
        return found + ["state has no units"]
    for uid, unit in units.items():
        if not isinstance(unit, dict):
            found.append(f"{uid}: unit is not a JSON object")
            continue
        found += [f"{uid}: {key} is not text" for key in UNIT_TEXT if not isinstance(unit.get(key), str)]
        badges = unit.get("badges")
        if not isinstance(badges, dict) or set(badges) != set(BADGES) or \
                any(type(v) is not bool for v in badges.values()):
            found.append(f"{uid}: badges must be exactly {', '.join(BADGES)}, each true or false")
            continue
        if unit.get("status") not in COLOURS:
            found.append(f"{uid}: status {unit.get('status')!r} is not one of {', '.join(COLOURS)}")
        for lower, higher in zip(BADGES, BADGES[1:]):
            if badges.get(higher) and not badges.get(lower):
                found.append(f"{uid}: badge {higher} is set but {lower} is not")
        if unit.get("status") == "green" and not str(unit.get("proof", "")).strip():
            found.append(f"{uid}: green needs a proof path")
        attempts, budget = unit.get("attempts"), unit.get("budget")
        if not is_int(attempts) or not is_int(budget) or attempts < 0 or budget < 1:
            found.append(f"{uid}: attempts and budget must be whole numbers, budget at least 1")
        elif attempts > budget:
            found.append(f"{uid}: {attempts} attempts used, budget {budget}")
    return found


class Run:
    def __init__(self, folder: Path) -> None:
        self.dir = folder
        self.state_path = folder / "state.json"
        self.ledger = folder / "ledger.md"
        self.heart = folder / "heartbeat.txt"
        self.status = folder / "STATUS.html"

    def load(self) -> dict:
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise Refused(f"state unreadable: {exc}") from exc
        found = problems(state)
        if found:
            raise Refused("state_unreadable: " + "; ".join(found))
        return state

    def save(self, state: dict, progress: bool = False) -> None:
        found = problems(state)
        if found:
            raise Refused("refused to save: " + "; ".join(found))
        stamp = now()
        state["last_checked"] = stamp
        if progress:
            state["last_real_progress"] = stamp
        atomic(self.state_path, json.dumps(state, indent=2) + "\n")
        atomic(self.heart, f"{stamp} status={state['status']} phase={state['phase']}\n")
        self.render(state)

    def render(self, state: dict) -> None:
        esc = html.escape
        cards = []
        for uid, unit in state["units"].items():
            colour, label, icon = COLOURS[unit["status"]]
            badges = "".join(
                f'<span class="badge {"on" if unit["badges"].get(b) else "off"}">'
                f'{b.upper().replace("_", "-")}: {"yes" if unit["badges"].get(b) else "no"}</span>'
                for b in BADGES
            )
            cards.append(
                f'<section class="card" style="border-left-color:{colour}">'
                f'<h2><span class="icon" style="background:{colour}">{icon}</span>'
                f'{esc(uid)} &middot; {esc(label)}</h2>'
                f'<dl><dt>Asked for</dt><dd>{esc(unit["asked"])}</dd>'
                f'<dt>Delivered</dt><dd>{esc(unit["delivered"]) or "Nothing yet."}</dd>'
                f'<dt>Proof</dt><dd><code>{esc(unit["proof"]) or "none yet"}</code></dd>'
                f'<dt>Owner</dt><dd>{esc(unit["owner"])}</dd>'
                f'<dt>Next step</dt><dd>{esc(unit["next"]) or "None."}</dd>'
                f'<dt>Tries used</dt><dd>{unit["attempts"]} of {unit["budget"]}</dd></dl>'
                f'<p class="badges">{badges}</p></section>'
            )
        ledger = esc(self.ledger.read_text(encoding="utf-8")) if self.ledger.exists() else ""
        title = f'{state["ticket"]} run status'
        page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<style>
:root {{ --bg:#f6f8fa; --fg:#1f2328; --card:#ffffff; --line:#d0d7de; --muted:#57606a; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg:#0d1117; --fg:#e6edf3; --card:#161b22; --line:#30363d; --muted:#9198a1; }}
}}
body {{ background:var(--bg); color:var(--fg); font:16px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;
  margin:0; padding:16px; }}
main {{ max-width:860px; margin:0 auto; }}
h1 {{ font-size:1.5rem; margin:0 0 4px; }}
.decide {{ background:var(--card); border:2px solid #0969da; border-radius:8px; padding:14px 16px; margin:16px 0; }}
.decide strong {{ display:block; font-size:.8rem; letter-spacing:.04em; text-transform:uppercase; color:#0969da; }}
.meta {{ color:var(--muted); font-size:.9rem; }}
.card {{ background:var(--card); border:1px solid var(--line); border-left:8px solid; border-radius:8px;
  padding:12px 16px; margin:12px 0; }}
.card h2 {{ font-size:1.05rem; margin:0 0 8px; }}
.icon {{ display:inline-block; color:#fff; border-radius:4px; padding:0 6px; margin-right:8px;
  font:700 .8rem/1.6 ui-monospace,Menlo,monospace; }}
dl {{ display:grid; grid-template-columns:110px 1fr; gap:4px 12px; margin:0; }}
dt {{ color:var(--muted); }} dd {{ margin:0; overflow-wrap:anywhere; }}
code, pre {{ font:13px/1.45 ui-monospace,Menlo,monospace; }}
pre {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px; overflow-x:auto; }}
.badge {{ display:inline-block; border-radius:999px; padding:1px 10px; margin:8px 6px 0 0; font-size:.75rem;
  border:1px solid var(--line); }}
.badge.on {{ background:#1a7f37; color:#fff; border-color:#1a7f37; }}
.badge.off {{ color:var(--muted); }}
@media (max-width:520px) {{ dl {{ grid-template-columns:1fr; }} }}
</style></head><body><main>
<h1>{esc(state["ticket"])}: {esc(state["goal"])}</h1>
<p class="meta">Run {esc(state["run_id"])} &middot; state: <b>{esc(state["status"])}</b> &middot;
phase: <b>{esc(state["phase"])}</b></p>
<div class="decide"><strong>The one thing to decide</strong>{esc(state["decision_for_phill"])}</div>
<p class="meta">Last checked: {esc(state["last_checked"])}<br>
Last real progress: {esc(state["last_real_progress"])}<br>
Stops no later than: {esc(state.get("hard_ceiling") or "not set")}<br>
Sandbox worktree: <code>{esc(state.get("worktree") or "not set")}</code><br>
Branch: <code>{esc(state.get("branch") or "not set")}</code> from <code>{esc(state.get("base_sha") or "not set")}</code></p>
<p class="meta">Colour key: green = done with a proof path, yellow = in progress, red = blocked, grey = not started.
The four badges are separate on purpose: LOCAL (exists in the sandbox), TESTED (a check ran and passed),
RELEASED (pushed and merged) and LIVE-VERIFIED (seen working where it runs).</p>
{"".join(cards)}
<h2>Finished work (do not redo)</h2>
<pre>{ledger}</pre>
<p class="meta">Built from state.json and ledger.md in this folder. Full detail: MORNING-REPORT.md and DECISIONS.md.</p>
</main></body></html>
"""
        atomic(self.status, page)


def cell(text: str) -> str:
    """One table cell. Newlines collapse to spaces; backslashes are escaped BEFORE pipes,
    because a backslash left in front of an escaped pipe cancels the escape and adds a
    column (review round 1 on 84383b51)."""
    return " ".join(str(text).split()).replace("\\", "\\\\").replace("|", "\\|")


def parse_init(args: list[str]) -> dict:
    opts: dict = {"units": []}
    singles = {"--run-id", "--ticket", "--goal", "--ceiling", "--worktree", "--branch", "--base-sha", "--owner"}
    i = 0
    while i < len(args):
        flag = args[i]
        if flag == "--unit" and i + 2 < len(args):
            opts["units"].append((args[i + 1], args[i + 2]))
            i += 3
        elif flag in singles and i + 1 < len(args):
            opts[flag[2:].replace("-", "_")] = args[i + 1]
            i += 2
        else:
            raise Refused(f"init: unexpected argument {flag!r}")
    for need in ("run_id", "ticket", "goal"):
        if not opts.get(need, "").strip():
            raise Refused(f"init needs --{need.replace('_', '-')}")
    ids = [uid for uid, _ in opts["units"]]
    if len(ids) != len(set(ids)) or any(not uid.strip() or "|" in uid for uid in ids):
        raise Refused("unit ids must be unique, non-empty and free of '|'")
    return opts


def init(run: Run, args: list[str]) -> None:
    opts = parse_init(args)
    if run.state_path.exists():
        raise Refused("state.json already exists; refusing to reset it")
    run.dir.mkdir(parents=True, exist_ok=True)
    owner = opts.get("owner") or "Run lead"
    stamp = now()
    state = {
        "run_id": opts["run_id"], "ticket": opts["ticket"], "goal": opts["goal"],
        "status": "ALIVE", "phase": "preflight", "launched": stamp,
        "hard_ceiling": opts.get("ceiling", ""), "worktree": opts.get("worktree", ""),
        "branch": opts.get("branch", ""), "base_sha": opts.get("base_sha", ""),
        "decision_for_phill": "Nothing to decide yet. The run has just started.",
        "last_checked": stamp, "last_real_progress": stamp,
        "units": {
            uid: {"asked": title, "status": "grey", "delivered": "", "proof": "", "owner": owner,
                  "next": "", "attempts": 0, "budget": 3, "badges": {b: False for b in BADGES}}
            for uid, title in (opts["units"] or DEFAULT_UNITS)
        },
    }
    for name in COPIED_TEMPLATES:
        target = run.dir / name
        if not target.exists():
            shutil.copyfile(TEMPLATES / name, target)
    (run.dir / "reflections").mkdir(exist_ok=True)
    (run.dir / "evidence").mkdir(exist_ok=True)
    if not run.ledger.exists():
        atomic(run.ledger, "# Ledger: completed units (do not redo)\n\n"
                           "| Unit | Finished | Digest | Evidence |\n|---|---|---|---|\n")
    run.save(state, progress=True)
    print(f"gatehouse: run {opts['run_id']} started in {run.dir}")


def main(argv: list[str]) -> int:
    args = argv[1:]
    folder = Path(os.environ.get("GATEHOUSE_DIR") or os.getcwd())
    if args[:1] == ["--dir"] and len(args) > 1:
        folder, args = Path(args[1]), args[2:]
    run = Run(folder.resolve())
    cmd, rest = (args[0], args[1:]) if args else ("", [])
    try:
        if cmd == "init":
            init(run, rest)
            return 0
        if cmd not in {"phase", "unit", "attempt", "decide", "ledger", "beat", "render"}:
            print(__doc__)
            return 2
        state = run.load()
        progress = "--progress" in rest
        rest = [a for a in rest if a != "--progress"]
        if cmd in {"unit", "attempt"} and (not rest or rest[0] not in state["units"]):
            raise Refused(f"unknown unit {rest[0] if rest else '(none)'}; units are {', '.join(state['units'])}")
        if cmd == "phase":
            if not rest:
                raise Refused("phase needs a name")
            state["phase"] = " ".join(rest[0].split())  # heartbeat.txt is one line
            if not state["phase"]:
                raise Refused("phase needs a name")
            if "--status" in rest:
                state["status"] = rest[rest.index("--status") + 1] if rest.index("--status") + 1 < len(rest) else ""
            progress = True
        elif cmd == "unit":
            unit = state["units"][rest[0]]
            for pair in rest[1:]:
                key, sep, value = pair.partition("=")
                if not sep:
                    raise Refused(f"expected key=value, got {pair!r}")
                if key in BADGES:
                    if value not in {"yes", "no"}:
                        raise Refused(f"badge {key} takes yes or no")
                    unit["badges"][key] = value == "yes"
                elif key in {"attempts", "budget"}:
                    raise Refused(f"{key} changes only through the attempt command; the budget is fixed at init")
                elif key in UNIT_TEXT or key == "status":
                    unit[key] = value
                else:
                    raise Refused(f"unknown field {key}")
        elif cmd == "attempt":
            unit = state["units"][rest[0]]
            if unit["attempts"] >= unit["budget"]:
                unit["status"] = "red"
                unit["next"] = "Budget used. Write the blocker and the reversible fallback, then move on."
                run.save(state)
                print(f"STALL {rest[0]}: {unit['attempts']} of {unit['budget']} attempts used; marked red")
                return 3
            unit["attempts"] += 1
        elif cmd == "decide":
            if not rest or not rest[0].strip():
                raise Refused("decide needs the one question")
            state["decision_for_phill"] = rest[0]
        elif cmd == "ledger":
            if len(rest) != 3:
                raise Refused('ledger needs ID "<digest>" "<evidence path>"')
            uid = cell(rest[0])
            prior = run.ledger.read_text(encoding="utf-8").splitlines() if run.ledger.exists() else []
            if any(line.startswith(f"| {uid} |") for line in prior):
                print(f"ledger: {uid} is already recorded; duplicate ignored")
            else:
                with run.ledger.open("a", encoding="utf-8") as fh:
                    fh.write(f"| {uid} | {now()} | {cell(rest[1])} | {cell(rest[2])} |\n")
                progress = True
        run.save(state, progress=progress)
        return 0
    except Refused as exc:
        print(f"gatehouse: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
