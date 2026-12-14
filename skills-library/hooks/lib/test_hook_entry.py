"""One rule decides whether a settings.json hook entry is installed (grill 18, 08/11/2026).

Review rounds 4, 5, 7 and 8 each found an installer that took a hook entry for the installed gate
when it was not one: a lookalike file name, an echo naming the file, then the exact command with
"async": true (an async hook cannot block) or "type": "prompt". Round 7 fixed one installer and
round 8 found the same rule copied in the other. So the rule lives once, in hooks/lib/hook_entry.py,
and this file runs the same cases against every installer that uses it.

UNI-3522 is the other half: an installer that did not recognise its own gate added a second entry,
and two release gates ran at once. Both halves are held here, against the same cases.

The search test finds hook installers by reading the repo, not from a fixed list. An installer
that registers a PreToolUse hook must call the shared rule, or be named in NOT_YET with a reason.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parent
REPO = LIB.parents[1]

# Installers outside the grill 18 change. They keep their own rule until they are moved over;
# each name must still exist, so this list cannot go stale without a test failing.
NOT_YET = {
    "hooks/phone/install/install-phone-gate.py": "phone gate installer, outside grill 18",
    "skills/standards-guard/install/install-standards-egress-gate.py":
        "standards egress installer, outside grill 18",
}
# plugins/ holds other repositories (marketplace clones, plugin caches); their installers are
# not this library's and are reviewed where they live.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".tmp-enforce", "plugins"}


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def second_interpreter(tmp: Path) -> str:
    """Another path to a Python that really runs, as a second python3 on the machine would be."""
    tmp = tmp.resolve()
    venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(tmp / "other")
    return str(tmp / "other" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


def tail_of(command: str) -> str:
    """The installer's command from the script on, quotes included."""
    return command[command.rindex(' "') + 1:]


def lookalikes(command: str) -> dict[str, dict]:
    """Hook entries that carry the installer's command but do not guard as its entry does."""
    base = {"type": "command", "command": command}
    return {
        "async": {**base, "async": True},
        "prompt type": {**base, "type": "prompt"},
        "unknown extra key": {**base, "asyncRewake": True},
        "command in a list": {**base, "command": [command]},
        "once": {**base, "once": True},
        "condition": {**base, "if": "Bash(ls *)"},
        "exec form": {**base, "args": []},
        "powershell shell": {**base, "shell": "powershell"},
        "goes ahead on failure": {**base, "onFailure": "continue"},
        "shorter than the default timeout": {**base, "timeout": 599},
        "timeout is text": {**base, "timeout": "3600"},
        "timeout is a boolean": {**base, "timeout": True},
        "timeout is infinite": {**base, "timeout": float("inf")},
        "status message is not text": {**base, "statusMessage": 1},
    }


def broken_commands(command: str) -> dict[str, str]:
    """Commands that name the gate but would not run it, or would not run it the same way."""
    tail, python = tail_of(command), sys.executable
    not_python = "C:/Windows/System32/where.exe" if os.name == "nt" else "/bin/sh"
    return {
        "echo": f"echo {tail}",
        "interpreter that is not there": f'"/no/such/python3" {tail}',
        "program that is not Python": f'"{not_python}" {tail}',
        "interpreter found by PATH": f"python3 {tail}",
        "failure swallowed": f'"{python}" {tail} || true',
        "never reached": f'true || "{python}" {tail}',
        "put in the background": f'"{python}" {tail} &',
        "extra argument": f'"{python}" {tail} --dry-run',
        "interpreter given code instead": f'"{python}" -c pass {tail}',
        "wrapper with a time limit": f'timeout 1 "{python}" {tail}',
        "other script, same file name": f'"{python}" ' + tail.replace('"', '"/elsewhere', 1),
        "unbalanced quote": f'"{python}" {tail}"',
        "split over two lines": f'"{python}"\n{tail}',
        "our own command, split over two lines": command[:-len(tail)].rstrip() + "\n" + tail,
        "split by a carriage return": f'"{python}" \r{tail}',
        "substitution in the interpreter": f'"$(echo {python})" {tail}',
        "path that goes through another folder": f'"{python}" ' + through_another_folder(tail),
    }


def through_another_folder(tail: str) -> str:
    """The script path with "sub/.." in it. If sub is a link, that is a different file."""
    cut = max(tail[:tail.rindex('"')].rfind("/"), tail[:tail.rindex('"')].rfind("\\"))
    return f"{tail[:cut]}{tail[cut]}sub{tail[cut]}..{tail[cut:]}"


def programs_that_are_not_python(folder: Path) -> dict[str, str]:
    """Programs that start, and do not run a script the way Python does."""
    posix = {"answers 73": "exit 73", "answers 0": "exit 0", "prints what it was given": 'echo "$@"',
             "prints the question back": 'echo "$2"',
             "runs code but not scripts":
                 f'if [ "$1" = -c ]; then exec "{sys.executable}" "$@"; fi; exit 0'}
    windows = {"answers 73": "@exit /b 73", "answers 0": "@exit /b 0",
               "prints what it was given": "@echo %*", "prints the question back": "@echo %2"}
    out = {}
    for number, (label, body) in enumerate((windows if os.name == "nt" else posix).items()):
        path = folder / f"not-python-{number}{'.cmd' if os.name == 'nt' else ''}"
        path.write_text(body + "\n" if os.name == "nt" else f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
        out[label] = str(path)
    return out


class Installer:
    """One installer, driven against a settings.json in a temporary folder."""

    def __init__(self, label, module, settings, matchers, command, run):
        self.label, self.module, self.settings = label, module, settings
        self.matchers, self.command, self.run = matchers, command, run

    def install(self, data: dict) -> dict:
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        self.run()
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def exact_matchers(self, data: dict) -> list[str]:
        written = {"type": "command", "command": self.command}
        return sorted(item.get("matcher") for item in data["hooks"]["PreToolUse"]
                      if written in item.get("hooks", []))

    def entries(self, data: dict) -> dict[str, list]:
        """Every hook that names this gate, under each matcher the installer owns."""
        return {m: [h for i in data["hooks"]["PreToolUse"] if i["matcher"] == m
                    for h in i["hooks"] if self.label + ".py" in json.dumps(h)]
                for m in self.matchers}

    def start(self, *hooks: dict) -> dict:
        """Settings that hold these hooks, each as its own item, under every matcher."""
        return {"hooks": {"PreToolUse": [{"matcher": m, "hooks": [dict(h)]}
                                         for h in hooks for m in self.matchers]}}


def release_installer(tmp: Path) -> Installer:
    m = load("install_pr_release_gate_entry",
             REPO / "skills" / "pr-release-gate" / "scripts" / "install_pr_release_gate.py")
    m.SETTINGS = tmp / "settings.json"
    m.GATE = Path("/opt/pr-release-gate-test/pr_release_gate.py")
    m.PROBE = lambda command: True     # the rules here are for a gate that serves every tool
    return Installer("pr_release_gate", m, m.SETTINGS, m.MATCHERS, m.hook_command(),
                     m.install_claude_hook)


def supabase_installer(tmp: Path) -> Installer:
    m = load("install_supabase_write_gate_entry",
             REPO / "skills" / "supabase-write-gate" / "scripts" / "install_supabase_write_gate.py")
    m.SETTINGS = tmp / "settings.json"
    m.HOOK = tmp / "supabase_write_gate.py"
    m.HOOK.write_text("# stand-in\n", encoding="utf-8")
    m.PROBE = lambda command: True

    def run():
        assert m.main() == 0

    return Installer("supabase_write_gate", m, m.SETTINGS, m.MATCHERS, m.hook_command(), run)


class EveryInstaller(unittest.TestCase):
    def installers(self):
        for make in (release_installer, supabase_installer):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            yield make(Path(tmp.name))


class EveryInstallerCountsOnlyItsOwnEntry(EveryInstaller):
    def test_lookalike_entries_do_not_count_as_installed(self):
        for inst in self.installers():
            for label, shape in lookalikes(inst.command).items():
                with self.subTest(installer=inst.label, shape=label):
                    got = inst.install(inst.start(shape))
                    self.assertEqual(inst.exact_matchers(got), sorted(inst.matchers))

    def test_the_exact_entry_counts_and_gets_no_twin(self):
        for inst in self.installers():
            with self.subTest(installer=inst.label):
                data = inst.start({"type": "command", "command": inst.command})
                self.assertEqual(inst.install(data), data)

    def test_a_second_run_changes_nothing(self):
        for inst in self.installers():
            with self.subTest(installer=inst.label):
                once = inst.install({})
                self.assertEqual(inst.exact_matchers(once), sorted(inst.matchers))
                self.assertEqual(inst.install(once), once)

    def test_the_entry_under_another_matcher_does_not_count(self):
        for inst in self.installers():
            with self.subTest(installer=inst.label):
                data = {"hooks": {"PreToolUse": [
                    {"matcher": "Read", "hooks": [{"type": "command", "command": inst.command}]}]}}
                got = [m for m in inst.exact_matchers(inst.install(data)) if m != "Read"]
                self.assertEqual(got, sorted(inst.matchers))

    def test_a_command_that_would_not_run_the_gate_does_not_count_and_is_left_alone(self):
        for inst in self.installers():
            for label, command in broken_commands(inst.command).items():
                with self.subTest(installer=inst.label, command=label):
                    data = inst.start({"type": "command", "command": command})
                    got = inst.install(data)
                    self.assertEqual(inst.exact_matchers(got), sorted(inst.matchers))
                    self.assertEqual(got["hooks"]["PreToolUse"][:len(inst.matchers)],
                                     data["hooks"]["PreToolUse"])


class OneSoundEntryPerMatcher(EveryInstaller):
    """UNI-3522: one entry per matcher, whoever wrote it. Matching hooks run in parallel, so two
    entries for the release gate ran two test runs at once, they collided, and a good push failed."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.other = second_interpreter(Path(tmp.name))

    def under_other(self, inst, **extra) -> dict:
        return {"type": "command", "command": f'"{self.other}" {tail_of(inst.command)}', **extra}

    def test_two_interpreters_leave_one_entry(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                first = self.under_other(inst)
                got = inst.install(inst.start(first))
                self.assertEqual(inst.entries(got), {m: [first] for m in inst.matchers})

    def test_timeout_and_block_entry_is_kept_not_twinned(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                mine = {"type": "command", "command": inst.command, "timeout": 3600,
                        "onFailure": "block", "statusMessage": "checking"}
                got = inst.install(inst.start(mine))
                self.assertEqual(inst.entries(got), {m: [mine] for m in inst.matchers})

    @unittest.skipUnless(os.name == "nt", "a backslash is an ordinary character in a POSIX path")
    def test_the_other_slash_in_the_script_path_is_the_same_script(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                mine = {"type": "command", "command": inst.command.replace("\\", "/")}
                got = inst.install(inst.start(mine))
                self.assertEqual(inst.entries(got), {m: [mine] for m in inst.matchers})

    def test_a_twin_already_there_is_removed(self):
        for inst in self.installers():
            strong = self.under_other(inst, timeout=3600, onFailure="block")
            weak = {"type": "command", "command": inst.command}
            for order in ((strong, weak), (weak, strong)):
                with self.subTest(inst.label, first=order[0]):
                    got = inst.install(inst.start(*order))
                    self.assertEqual(inst.entries(got), {m: [strong] for m in inst.matchers})
                    # No settings item is left behind with nothing in it.
                    self.assertNotIn([], [i["hooks"] for i in got["hooks"]["PreToolUse"]])
                    self.assertEqual(inst.install(got), got)

    def test_the_survivor_is_as_strong_as_every_entry_removed(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                waits = {"type": "command", "command": inst.command, "timeout": 3600}
                got = inst.install(inst.start(waits, self.under_other(inst, onFailure="block")))
                want = self.under_other(inst, onFailure="block", timeout=3600)
                self.assertEqual(inst.entries(got), {m: [want] for m in inst.matchers})

    def test_a_lookalike_never_takes_a_sound_entry_with_it(self):
        for inst in self.installers():
            for label, shape in lookalikes(inst.command).items():
                for order in (0, 1):
                    with self.subTest(installer=inst.label, shape=label, order=order):
                        good = {"type": "command", "command": inst.command}
                        data = inst.start(*((shape, good) if order else (good, shape)))
                        self.assertEqual(json.dumps(inst.install(data)), json.dumps(data))

    def test_everything_else_in_the_file_is_untouched(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                twin, other = self.under_other(inst), {"type": "command", "command": "echo other"}
                data = inst.start({"type": "command", "command": inst.command})
                data["model"] = "kept"
                data["hooks"]["PreToolUse"] += [
                    {"matcher": inst.matchers[0], "hooks": [other, twin]},
                    {"matcher": "Read", "hooks": [twin]},
                    {"matcher": inst.matchers[0], "hooks": [twin], "note": "not the shape we write"},
                    {"matcher": inst.matchers[0], "hooks": []},
                    "not an item"]
                want = json.loads(json.dumps(data))
                want["hooks"]["PreToolUse"][len(inst.matchers)]["hooks"] = [other]
                self.assertEqual(inst.install(data), want)

    def test_a_change_is_backed_up_and_no_change_writes_nothing(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                before = '{"hooks": {"PreToolUse": []}}'
                inst.settings.write_text(before, encoding="utf-8")
                inst.run()
                backups = list(inst.settings.parent.glob("settings.json.bak*"))
                self.assertEqual([b.read_text(encoding="utf-8") for b in backups], [before])
                compact = json.dumps(json.loads(inst.settings.read_text(encoding="utf-8")))
                inst.settings.write_text(compact, encoding="utf-8")
                inst.run()
                self.assertEqual(inst.settings.read_text(encoding="utf-8"), compact)
                self.assertEqual(list(inst.settings.parent.glob("settings.json.bak*")), backups)


    def test_the_file_keeps_its_own_line_endings(self):
        # Compared as bytes. Read as text, a file with every line changed looks untouched.
        for inst in self.installers():
            # None: no file yet. The Supabase installer refuses that, so one installer makes it.
            for before in ("\n", "\r\n", *([None] if inst.label == "pr_release_gate" else [])):
                with self.subTest(inst.label, before=before):
                    inst.settings.unlink(missing_ok=True)
                    if before is not None:
                        text = json.dumps({"model": "kept", "hooks": {"PreToolUse": []}}, indent=2)
                        inst.settings.write_bytes((text + "\n").replace("\n", before).encode())
                    inst.run()
                    got = inst.settings.read_bytes()
                    text = json.dumps(json.loads(got), indent=2, ensure_ascii=False) + "\n"
                    self.assertEqual(
                        got, text.replace("\n", before or os.linesep).encode("utf-8"))

    def test_a_program_that_is_not_python_never_takes_the_gates_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            for label, program in programs_that_are_not_python(Path(tmp).resolve()).items():
                for inst in self.installers():
                    with self.subTest(inst.label, program=label):
                        hook = {"type": "command", "command": f'"{program}" {tail_of(inst.command)}',
                                "timeout": 3600, "onFailure": "block"}
                        got = inst.install(inst.start(hook))
                        self.assertEqual(inst.exact_matchers(got), sorted(inst.matchers))

    def test_a_write_touches_no_other_file(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                inst.settings.write_text("{}", encoding="utf-8")
                neighbour = inst.settings.with_name("settings.json.tmp")
                neighbour.write_text("someone else's", encoding="utf-8")
                inst.run()
                self.assertEqual(neighbour.read_text(encoding="utf-8"), "someone else's")
                self.assertFalse(inst.settings.is_symlink())

    @unittest.skipIf(os.name == "nt", "Windows has no group and other permission bits")
    def test_settings_are_never_readable_by_others_while_they_are_written(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                inst.settings.write_text("{}", encoding="utf-8")
                inst.settings.chmod(0o600)
                seen = []

                def watch(real):
                    def call(*args, **kwargs):
                        seen.extend(p.name for p in inst.settings.parent.glob("settings.json*")
                                    if p.stat().st_mode & 0o077)
                        return real(*args, **kwargs)
                    return call

                # Every step that could set the permissions late, or publish the file.
                with mock.patch("shutil.copymode", watch(shutil.copymode)), \
                        mock.patch("os.chmod", watch(os.chmod)), \
                        mock.patch("os.replace", watch(os.replace)):
                    old = os.umask(0o022)
                    try:
                        inst.run()
                    finally:
                        os.umask(old)
                self.assertEqual(seen, [])
                for path in inst.settings.parent.glob("settings.json*"):
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600, path.name)

    @unittest.skipIf(os.name == "nt", "Windows has no group and other permission bits")
    def test_the_file_keeps_its_own_permissions(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                inst.settings.write_text("{}", encoding="utf-8")
                inst.settings.chmod(0o640)
                inst.run()
                for path in inst.settings.parent.glob("settings.json*"):
                    self.assertEqual(path.stat().st_mode & 0o777, 0o640, path.name)

    def test_a_failed_write_leaves_the_file_as_it_was(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                inst.settings.write_text("{}", encoding="utf-8")
                with mock.patch("os.replace", side_effect=OSError("full")), \
                        self.assertRaises(OSError):
                    inst.run()
                self.assertEqual(inst.settings.read_text(encoding="utf-8"), "{}")
                left = [p.name for p in inst.settings.parent.glob("settings.json*")
                        if ".bak." not in p.name]
                self.assertEqual(left, ["settings.json"])


class AWiderMatcherReplacesTheOldOnes(EveryInstaller):
    """UNI-3634: the gate is registered for every tool that can act. Each entry from before is moved,
    never left beside the new one: two release gates on one command collided (UNI-3522)."""

    OLD = {"pr_release_gate": ("Bash", "PowerShell"),
           "supabase_write_gate": ("mcp__.*[Ss]upabase.*", "Bash", "PowerShell")}
    SEEN = ("Bash", "PowerShell", "Monitor", "mcp__terminal__run_in_terminal",
            "mcp__Desktop_Commander__start_process", "mcp__claude_ai_Supabase__apply_migration",
            "mcp__8777c965-460d-4500-92f4-872faed47b19__apply_migration",
            "mcp__github__merge_pull_request", "AToolAddedNextYear", "ReadAndRun", "BashRead")

    def old(self, inst, **extra) -> dict:
        hook = {"type": "command", "command": inst.command, **extra}
        return {"hooks": {"PreToolUse": [{"matcher": m, "hooks": [dict(hook)]}
                                         for m in self.OLD[inst.label]]}}

    def test_old_entries_become_one(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                got = inst.install(self.old(inst))
                self.assertEqual(got["hooks"]["PreToolUse"], [
                    {"matcher": inst.matchers[0],
                     "hooks": [{"type": "command", "command": inst.command}]}])
                self.assertEqual(inst.install(got), got)

    def test_the_strongest_old_entry_is_the_one_kept(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                data = self.old(inst)
                data["hooks"]["PreToolUse"][0]["hooks"][0].update(timeout=3600, onFailure="block")
                got = inst.install(data)["hooks"]["PreToolUse"]
                self.assertEqual([i["matcher"] for i in got], list(inst.matchers))
                self.assertEqual(got[0]["hooks"], [{"type": "command", "command": inst.command,
                                                    "timeout": 3600, "onFailure": "block"}])

    def test_another_hook_under_an_old_matcher_stays_there(self):
        other = {"type": "command", "command": "python other.py"}
        for inst in self.installers():
            with self.subTest(inst.label):
                data = self.old(inst)
                data["hooks"]["PreToolUse"][0]["hooks"].append(other)
                got = inst.install(data)["hooks"]["PreToolUse"]
                self.assertIn({"matcher": self.OLD[inst.label][0], "hooks": [other]}, got)
                self.assertEqual(len(got), 2)

    def test_an_old_entry_that_cannot_block_is_left_and_reported(self):
        for inst in self.installers():
            with self.subTest(inst.label):
                weak = self.old(inst, **{"async": True})
                got = inst.install(weak)
                self.assertEqual(inst.exact_matchers(got), list(inst.matchers))
                self.assertEqual(len(got["hooks"]["PreToolUse"]), len(self.OLD[inst.label]) + 1)

    def test_one_matcher_sees_every_tool_that_can_act_and_no_file_tool(self):
        for inst in self.installers():
            (matcher,) = inst.matchers
            for tool in self.SEEN:
                with self.subTest(installer=inst.label, tool=tool):
                    self.assertTrue(re.search(matcher, tool))
            for tool in ("Read", "Edit", "Write", "NotebookEdit", "Glob", "Grep"):
                with self.subTest(installer=inst.label, tool=tool):
                    self.assertFalse(re.search(matcher, tool))

    def test_only_one_matcher_can_replace_others(self):
        sys.path.insert(0, str(LIB))
        self.addCleanup(sys.path.remove, str(LIB))
        import hook_entry
        with self.assertRaises(ValueError):
            hook_entry.ensure([], ("A", "B"), 'python "x.py"', ("C",))


class SupabaseMatcherFitsTheInstalledHook(unittest.TestCase):
    """Review of UNI-3774, P1: a wide supabase entry outlived a failed probe and kept blocking
    every MCP call. Real stand-in hooks, run by the installer's own probe."""

    REFUSES = ("import json, sys\nif not (json.load(sys.stdin).get('tool_input') or {})"
               ".get('command'):\n    sys.exit(2)\n")
    SERVES = "import json, sys\njson.load(sys.stdin)\n"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.m = load("install_supabase_write_gate_fit",
                      REPO / "skills" / "supabase-write-gate" / "scripts"
                      / "install_supabase_write_gate.py")
        self.m.SETTINGS = self.tmp / "settings.json"
        self.m.HOOK = self.tmp / "supabase_write_gate.py"
        self.m.SETTINGS.write_text('{"hooks": {}}\n', encoding="utf-8")

    def install(self, hook: str) -> list[str]:
        self.m.HOOK.write_text(hook, encoding="utf-8")
        self.assertEqual(self.m.main(), 0)
        pre = json.loads(self.m.SETTINGS.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        return sorted(item["matcher"] for item in pre
                      if any("supabase_write_gate.py" in h.get("command", "")
                             for h in item.get("hooks", [])))

    def test_wide_then_refusing_leaves_only_the_narrow_matcher(self):
        narrow = "^(?:" + "|".join(self.m.RETIRED) + ")$"
        self.assertEqual(self.install(self.SERVES), [self.m.MATCHER])
        self.assertEqual(self.install(self.REFUSES), [narrow])

    def test_refusing_then_serving_leaves_only_the_wide_matcher(self):
        self.install(self.REFUSES)
        self.assertEqual(self.install(self.SERVES), [self.m.MATCHER])


class EveryHookInstallerUsesTheSharedRule(unittest.TestCase):
    @staticmethod
    def hook_installers() -> list[str]:
        found = []
        for path in REPO.rglob("install*.py"):
            rel = path.relative_to(REPO)
            if SKIP_DIRS & set(rel.parts) or "tests" in rel.parts:
                continue
            if "PreToolUse" in path.read_text(encoding="utf-8", errors="replace"):
                found.append(rel.as_posix())
        return sorted(found)

    def test_the_search_finds_the_two_installers_this_change_moved(self):
        found = self.hook_installers()
        for rel in ("skills/pr-release-gate/scripts/install_pr_release_gate.py",
                    "skills/supabase-write-gate/scripts/install_supabase_write_gate.py"):
            self.assertIn(rel, found)

    def test_every_hook_installer_calls_hook_entry(self):
        for rel in self.hook_installers():
            if rel in NOT_YET:
                continue
            with self.subTest(rel):
                text = (REPO / rel).read_text(encoding="utf-8")
                # The entry rule by name: hook_entry also owns the home rule (UNI-3643), so
                # importing it is not the same as using the entry rule.
                self.assertIn("register_fitting", text)

    def test_not_yet_names_only_installers_that_exist_and_still_need_moving(self):
        found = self.hook_installers()
        for rel in NOT_YET:
            with self.subTest(rel):
                self.assertIn(rel, found)
                self.assertNotIn("register_fitting", (REPO / rel).read_text(encoding="utf-8"))


class TheRuleItself(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(LIB))
        self.addCleanup(sys.path.remove, str(LIB))
        import hook_entry
        self.rule = hook_entry
        self.command = f'"{sys.executable}" "/opt/gate.py" hook'
        self.good = {"matcher": "Bash", "hooks": [{"type": "command", "command": self.command}]}

    def test_only_the_exact_matcher_and_item_shape_count(self):
        self.assertEqual(self.rule.ensure([self.good], ("Bash",), self.command).added, [])
        for label, item in {"other matcher": {**self.good, "matcher": "PowerShell"},
                            "extra item key": {**self.good, "if": "x"},
                            "hooks not a list": {"matcher": "Bash", "hooks": self.command},
                            "item not a dict": ["Bash"]}.items():
            with self.subTest(label):
                self.assertEqual(self.rule.ensure([item], ("Bash",), self.command).added, ["Bash"])

    def test_ensure_adds_only_missing_matchers(self):
        pre = [self.good]
        self.assertEqual(self.rule.ensure(pre, ("Bash", "PowerShell"), self.command).added,
                         ["PowerShell"])
        self.assertEqual(self.rule.ensure(pre, ("Bash", "PowerShell"), self.command).added, [])
        self.assertEqual([i["matcher"] for i in pre], ["Bash", "PowerShell"])

    def test_an_entry_it_cannot_place_is_reported_not_hidden(self):
        hook = self.good["hooks"][0]
        pre = [{"matcher": "*", "hooks": [hook]},
               {"matcher": "Bash", "hooks": [{**hook, "async": True}]}]
        self.assertEqual(self.rule.ensure(pre, ("Bash",), self.command).unplaced, ["*", "Bash"])
        self.assertEqual(self.rule.ensure([], ("Bash",), self.command).unplaced, [])


if __name__ == "__main__":
    unittest.main()
