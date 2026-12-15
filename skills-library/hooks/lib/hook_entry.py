"""Which settings.json hook entry is an installer's own: one rule for every installer (grill 18).

Review rounds 4, 5, 7 and 8 of grill 18 each found an installer that took a hook entry for the
installed gate when it was not one: a lookalike file name, an echo naming the file, then the exact
command with "async": true (an async hook cannot block) or "type": "prompt". Round 7 fixed one
installer; round 8 found the same rule copied in the other. So the rule lives here, once, and every
installer that registers a PreToolUse hook calls it (hooks/lib/test_hook_entry.py finds them).

That rule counted only the exact entry the installer writes, and said a gate that runs twice is
safe. UNI-3522 showed it is not: matching hooks run in parallel, so two release gates started two
test runs at once, they collided on the same files, and a good push was refused. The rule also
missed an entry with "timeout" or "onFailure", or under another interpreter, and added a twin.

So ensure() now does two things under each matcher. It makes sure one SOUND entry exists, and it
removes any other sound one. Sound is still an allow-list, of shapes that guard at least as well as
the entry we write:
  - the item's keys are exactly "matcher" and "hooks", under the exact matcher;
  - the entry is type "command", and any other key is in EXTRA with a value that does not weaken it;
  - the command is `<interpreter> <our script> <our arguments>` and nothing else;
  - the script path is ours, spelled as we spell it. "sub/../" in a path can be another file when
    sub is a link, so nothing in a path is worked out (Windows: either slash, either case);
  - that interpreter ran a script of ours, the way the hook runs, and gave the computed answer.
    A name, a path or an exit code is not proof.
Only a sound entry is ever removed, and only while a sound one stays that is at least as strong.
An installer that moves to a wider matcher names the ones it replaces (`retired`). A sound entry
under a retired matcher counts as one under the new matcher and is moved there, so the gate does
not run twice on the tools both matchers cover (UNI-3634).
Anything else is left as it is, and reported when it names our script, because it may be a second
run of the gate that we cannot place.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path, PurePath
from typing import Iterable, NamedTuple

ITEM_KEYS = frozenset({"matcher", "hooks"})
# Claude Code's own default for a command hook, in seconds (code.claude.com/docs/en/hooks, read
# 29/11/2026). An entry without "timeout" waits this long, so a shorter one is weaker than ours.
DEFAULT_TIMEOUT = 600
EXTRA = {
    "timeout": lambda v: type(v) is int and v >= DEFAULT_TIMEOUT,
    "onFailure": lambda v: v == "block",
    "statusMessage": lambda v: isinstance(v, str),
}


class Change(NamedTuple):
    added: list[str]      # matchers that got this installer's entry
    removed: list[str]    # matchers that lost a sound entry another one covers, once for each
    unplaced: list[str]   # matchers of entries that name the script and were left alone

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


def entry(command: str) -> dict:
    """The one hook entry an installer writes."""
    return {"type": "command", "command": command}


def _argv(command: str) -> list[str]:
    """The words the shell passes on. Hook commands run in sh, or Git Bash on Windows, so the
    POSIX rules apply on both: quoted backslashes stay, unquoted ones go. A line break ends a
    command in the shell but is only a space to shlex, so a command with one is not read at all."""
    command = command.strip()
    if "\n" in command or "\r" in command:
        return []
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _split(argv: list[str]) -> tuple[list[str], list[str]]:
    """(interpreter words, script and arguments)."""
    n = 2 if argv[:1] == ["/usr/bin/env"] else 1
    return argv[:n], argv[n:]


def _same_script(a: str, b: str) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


@lru_cache(maxsize=None)     # one question per interpreter per run
def _runs_python(interpreter: tuple[str, ...]) -> bool:
    if not os.path.isabs(interpreter[0]):
        return False
    question = secrets.token_hex(16)
    try:
        run = subprocess.run([*interpreter, os.path.abspath(__file__), question], timeout=60,
                             stdin=subprocess.DEVNULL, capture_output=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return run.returncode == 0 and run.stdout.split() == [_answer(question).encode()]


def _answer(question: str) -> str:
    return hashlib.sha256(question.encode()).hexdigest()


def _runs_our_script(command: str, ours: str) -> bool:
    got, want = _argv(command), _argv(ours)
    if got == want:
        return True
    interpreter, tail = _split(got)
    script, *args = _split(want)[1]
    return bool(tail) and _same_script(tail[0], script) and tail[1:] == args \
        and _runs_python(tuple(interpreter))


def is_sound(hook, command: str) -> bool:
    return (isinstance(hook, dict) and hook.get("type") == "command"
            and isinstance(hook.get("command"), str)
            and all(k in EXTRA and EXTRA[k](v) for k, v in hook.items()
                    if k not in ("type", "command"))
            and _runs_our_script(hook["command"], command))


def _sound(pre: list, matcher: str, command: str) -> list[tuple[dict, dict]]:
    return [(item, hook) for item in pre
            if isinstance(item, dict) and set(item) == ITEM_KEYS and item["matcher"] == matcher
            and isinstance(item["hooks"], list)
            for hook in item["hooks"] if is_sound(hook, command)]


def _keep_one(pre: list, found: list[tuple[dict, dict]]) -> int:
    """Keep the strongest of these entries, as strong as all of them together; drop the rest."""
    _, keep = max(found, key=lambda pair: ("onFailure" in pair[1], pair[1].get("timeout", 0)))
    timeouts = [hook["timeout"] for _, hook in found if "timeout" in hook]
    if timeouts:
        keep["timeout"] = max(timeouts)
    for item, hook in found:
        if hook is not keep:
            item["hooks"][:] = [h for h in item["hooks"] if h is not hook]
            if not item["hooks"]:
                pre[:] = [i for i in pre if i is not item]
    return len(found) - 1


def _unplaced(pre: list, matchers: list[str], command: str) -> list[str]:
    placed = [id(hook) for m in matchers for _, hook in _sound(pre, m, command)]
    name = PurePath(_split(_argv(command))[1][0]).name
    return [str(item.get("matcher")) for item in pre
            if isinstance(item, dict) and isinstance(item.get("hooks"), list)
            for hook in item["hooks"] if id(hook) not in placed and name in json.dumps(hook)]


def ensure(pre: list, matchers: Iterable[str], command: str,
           retired: Iterable[str] = ()) -> Change:
    """Leave exactly one sound entry for this command under each matcher, changing `pre` in place.

    `command` is the installer's own: `<interpreter> "<script>" [arguments]`.
    `retired` names matchers that the one matcher given now covers."""
    if len(_split(_argv(command))[1]) < 1:
        raise ValueError(f"not an interpreter and a script: {command!r}")
    matchers, retired = list(matchers), list(retired)
    if retired and len(matchers) != 1:
        raise ValueError("only one matcher can replace the retired ones")
    added, removed = [], []
    owned = {m: len(_sound(pre, m, command)) for m in matchers}
    for old in retired:
        for item, hook in _sound(pre, old, command):
            item["hooks"][:] = [h for h in item["hooks"] if h is not hook]
            if not item["hooks"]:
                pre[:] = [i for i in pre if i is not item]
            pre.append({"matcher": matchers[0], "hooks": [hook]})
            removed.append(old)
    for matcher in matchers:
        found = _sound(pre, matcher, command)
        if found:
            _keep_one(pre, found)
        else:
            pre.append({"matcher": matcher, "hooks": [entry(command)]})
        if owned[matcher]:
            removed += [matcher] * (owned[matcher] - 1)
        else:
            added.append(matcher)
    return Change(added, removed, _unplaced(pre, matchers, command))


WINDOWS = os.name == "nt"
SPLIT_HOME = "refused, nothing written: HOME and the Windows profile name two different folders"


def _same_folder(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def home() -> Path:
    """The home every installer writes under. One rule here, so no installer resolves home another
    way (hooks/lib/test_installer_home.py finds every installer and holds it).

    Path.home() ignores HOME on Windows and reads USERPROFILE. A test that set only HOME to a
    temporary folder then ran an installer against the REAL settings.json: 17/08, 15/10 and
    30/11/2026 (UNI-3643), and on 04/12/2026 the pr-release-gate suite did it four times on
    PHILL_DESKTOP and left a hook that blocked every MCP tool (UNI-3774).

    macOS and Linux: HOME when it names an absolute folder, else Path.home().
    Windows: Claude Code reads %USERPROFILE%\\.claude, so the profile is the answer. When HOME is
    set and names another folder, nobody can say which was meant: writing to the profile reaches the
    real file a test moved away from, and writing to HOME installs a gate Claude Code never reads.
    So the installer stops here, before anything is read or written. Git Bash passes HOME as the
    same drive path, so a real run is unchanged. A test sets both names with home_env()."""
    given = os.environ.get("HOME", "")
    if not WINDOWS:
        return Path(given) if given and os.path.isabs(given) else Path.home()
    profile = os.environ.get("USERPROFILE") or str(Path.home())
    if given and not _same_folder(given, profile):
        raise SystemExit(f"{SPLIT_HOME}.\n  HOME:    {given}\n  profile: {profile}\n"
                         "Point both at the same folder, or unset HOME. A test: use home_env().")
    return Path(profile)


def home_env(folder) -> dict[str, str]:
    """For a test: the names that move the home folder, on every system, together."""
    return {"HOME": str(folder), "USERPROFILE": str(folder)}


# A call that runs no command and reaches no service. A hook registered for every tool must let
# it through, or every such tool (Agent, SendMessage, every MCP read) is refused.
PROBE_CALL = {"session_id": "hook-entry-probe", "hook_event_name": "PreToolUse",
              "tool_name": "mcp__hook_entry_probe__read_status", "tool_input": {}}


SERVES, REFUSES, UNKNOWN = "serves", "refuses", "unknown"


def probe_hook(command: str) -> str:
    """Ask the INSTALLED hook, run as Claude Code runs it, what it does with PROBE_CALL.

    The matcher an installer registers must fit the hook that is installed, not the hook in the
    repository. On 04/12/2026 the installer from main registered the every-tool matcher in front
    of an older installed gate that refuses any call without a shell command, so every MCP tool
    was blocked. The hook is asked, never assumed: a name, a version or a file is not proof.

    Three answers, because "could not ask" is not "said no" (review of UNI-3774, round 2): a
    timeout taken for a refusal moved a working every-tool gate back to the shells and left MCP
    merges unguarded.
      SERVES   exit 0, and stdout empty or JSON that neither denies, asks nor blocks.
      REFUSES  exit 2, or exit 0 with JSON that denies, asks or blocks.
      UNKNOWN  anything else: no script file, no start, a timeout, another exit code, or stdout
               that is not understood."""
    argv = _argv(command)
    tail = _split(argv)[1]
    if not tail or not os.path.isfile(tail[0]):
        return UNKNOWN
    payload = dict(PROBE_CALL, cwd=tempfile.gettempdir())
    try:
        run = subprocess.run(argv, input=json.dumps(payload).encode(), timeout=60,
                             capture_output=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return UNKNOWN
    if run.returncode == 2:
        return REFUSES
    if run.returncode != 0:
        return UNKNOWN
    return _answer_on_stdout(run.stdout)


def serves_every_tool(command: str) -> bool:
    return probe_hook(command) == SERVES


def _answer_on_stdout(stdout: bytes) -> str:
    """SERVES for nothing on stdout or JSON that lets the call run; REFUSES for JSON that denies,
    asks or blocks (a hook can refuse with exit 0); UNKNOWN for anything not understood."""
    text = stdout.decode("utf-8", "replace").strip()
    if not text:
        return SERVES
    try:
        data = json.loads(text)
    except ValueError:
        return UNKNOWN
    if not isinstance(data, dict):
        return UNKNOWN
    out = data.get("hookSpecificOutput")
    if data.get("continue") is False or data.get("decision") in ("block", "deny") \
            or (isinstance(out, dict) and out.get("permissionDecision") in ("deny", "ask")):
        return REFUSES
    if out is None or (isinstance(out, dict) and out.get("permissionDecision") in (None, "allow")):
        return SERVES
    return UNKNOWN


def register_fitting(settings: Path, command: str, wide: str, narrow: Iterable[str],
                     earlier: Iterable[str] = (), probe=None) -> Change:
    """register() under the matcher that fits the INSTALLED hook, moving every other one there.

    `wide` when probe_hook(command) (or `probe`) answers SERVES, `narrow` when it answers REFUSES.
    On UNKNOWN nothing is written and the installer stops: settings.json keeps whatever guarded
    it before. Every matcher this installer could have written -- the other choice and `earlier`
    -- is retired into the chosen one, so a move in either direction leaves one entry and no twin
    (UNI-3522), and a wide entry never outlives a refusal. Review of UNI-3774 found each installer
    handling only part of that list; the list now lives here, once. `narrow` with more than one
    matcher is joined into one anchored pattern, because only one matcher can take retired
    entries. A `probe` may answer True/False for SERVES/REFUSES."""
    answer = (probe or probe_hook)(command)
    answer = {True: SERVES, False: REFUSES}.get(answer, answer) if isinstance(answer, bool) \
        else answer
    if answer not in (SERVES, REFUSES):
        raise SystemExit(f"could not tell whether the installed hook serves every tool "
                         f"({command}); settings.json left unchanged. Fix the hook and rerun.")
    narrow = list(narrow)
    one_narrow = narrow[0] if len(narrow) == 1 else "^(?:" + "|".join(narrow) + ")$"
    chosen = wide if answer == SERVES else one_narrow
    if chosen != wide:
        print(f"the installed hook refuses a call with no command; registering {chosen} only. "
              "Update the installed hook and rerun to cover every tool.", file=sys.stderr)
    retired = [m for m in dict.fromkeys([wide, one_narrow, *narrow, *earlier]) if m != chosen]
    return register(settings, (chosen,), command, retired)


def _private_file(folder: Path, prefix: str, data: bytes, like: Path | None) -> Path:
    """A new file nobody else has, made 0600 before it holds a byte, then given `like`'s mode."""
    handle, name = tempfile.mkstemp(prefix=prefix, dir=folder)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        if like is not None:
            shutil.copymode(like, name)
    except BaseException:
        os.unlink(name)
        raise
    return Path(name)


def register(settings: Path, matchers: Iterable[str], command: str,
             retired: Iterable[str] = ()) -> Change:
    """ensure() on a settings.json. Backs up first, and writes nothing when nothing changed."""
    settings = Path(os.path.realpath(settings))     # never swap a symlink for a plain file
    before = settings.read_bytes() if settings.exists() else None
    data = json.loads(before.decode("utf-8")) if before is not None else {}
    change = ensure(data.setdefault("hooks", {}).setdefault("PreToolUse", []), matchers, command,
                    retired)
    name = PurePath(_split(_argv(command))[1][0]).name
    if change.changed:
        # ensure_ascii=False: the default rewrote every non-ASCII character in the user's settings.
        out = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        like, eol = None, os.linesep
        if before is not None:
            eol = "\r\n" if b"\r\n" in before else "\n"     # or every line would change
            like = settings
            stamp = time.strftime("%Y%m%d-%H%M%S")
            prefix = f"{settings.name}.bak.{stamp}-"
            print("backup:", _private_file(settings.parent, prefix, before, like))
        new = _private_file(settings.parent, f"{settings.name}.new.",
                            out.replace("\n", eol).encode("utf-8"), like)
        try:
            os.replace(new, settings)
        except BaseException:
            new.unlink()
            raise
    for matcher in change.added:
        print(f"REGISTERED PreToolUse[{matcher}] -> {name}")
    for matcher in change.removed:
        print(f"REMOVED PreToolUse[{matcher}] -> {name} (one other entry covers it)")
    if not change.changed:
        print(f"ALREADY REGISTERED: {name}")
    for matcher in change.unplaced:
        print(f"WARNING: an entry under PreToolUse[{matcher}] names {name} but is not one this "
              "installer can vouch for. It was left alone, and the gate may run twice. Read it.")
    return change


if __name__ == "__main__":      # what _runs_python() asks an interpreter to do
    # 3.9 is the oldest Python on the estate's Macs.
    if len(sys.argv) != 2 or sys.version_info < (3, 9):
        sys.exit(1)
    print(_answer(sys.argv[1]))
