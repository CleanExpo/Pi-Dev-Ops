#!/usr/bin/env python3
"""Every installer takes its home from hook_entry.home(), and that rule never guesses (UNI-3643).

Windows Python ignores HOME and reads USERPROFILE. A test that moved HOME only was safe on a Mac and
ran an installer against the real ~/.claude/settings.json on the Windows PC: 17/08, 15/10, 30/11 and
04/12/2026. Each time one test or one installer was corrected, and main ended up with three rules
(HOME first, USERPROFILE first, and Path.home()). Now there is one, in hooks/lib/hook_entry.py:

  - macOS and Linux: HOME when it is an absolute path, else Path.home();
  - Windows: the profile, and a stop before anything is written when HOME names another folder.

This file holds it four ways, on every system (the Windows rule is switched on by the test):
  1. the rule itself, case by case;
  2. each installer, started with HOME and USERPROFILE naming two folders that both hold a
     settings.json: it must stop with the rule's message and leave both folders byte for byte;
  3. each installer, loaded (not run) with both names on one folder: it must take that folder;
  4. no installer resolves the home another way, and no test that starts one moves HOME alone.

    python3 hooks/lib/test_installer_home.py
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parent
REPO = LIB.parents[1]
sys.path.insert(0, str(LIB))
import hook_entry  # noqa: E402

# Installers that do not take their home from hook_entry.home() yet, and why. Only ever shrinks;
# each name must still be an installer that does not import the rule.
NOT_YET = {
    "skills/forge/install/install-evidence-gate.py": "reads HOME itself, and its source from HOME/.claude",
    "hooks/unite-loop-breaker/install/install-unite-loop-breaker.py": "plugin marketplace sync, own tests",
    "skills/orchestrator/install/install_orchestrator.py": "macOS launchd job (Mac mini only)",
    "skills/estate-tidy/install/install_estate_tidy.py": "macOS launchd job",
    "skills/guardian/install/install_guardian.py": "macOS launchd job",
    "skills/pr-release-gate/install/install-receipt-autopublish.py": "macOS launchd job",
}


def tracked() -> list[str]:
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, text=True, check=True).stdout
    return [f for f in out.split("\n") if f.endswith(".py") and (REPO / f).is_file()]


def is_test(path: str) -> bool:
    p = Path(path)
    return p.name.startswith("test_") or p.name.endswith("_test.py") or "tests" in p.parts


def installers() -> list[str]:
    return sorted(f for f in tracked() if Path(f).name.startswith("install") and not is_test(f))


def moved() -> list[str]:
    return [f for f in installers() if f not in NOT_YET]


def contents(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


# Start an installer as bootstrap.sh does, with the Windows rule on, whatever this system is.
# The rule module is imported first from LIB, so the installer's own import gets the same object.
RUN = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); import hook_entry; hook_entry.WINDOWS = True; "
       "path = sys.argv[2]; sys.argv = [path]; runpy.run_path(path, run_name='__main__')")
# Load an installer without running it, and report every home the rule gave it.
LOAD = ("import json, runpy, sys; sys.path.insert(0, sys.argv[1]); import hook_entry; hook_entry.WINDOWS = True\n"
        "seen = []; rule = hook_entry.home\n"
        "def home():\n    seen.append(str(rule())); return rule()\n"
        "hook_entry.home = home\n"
        "g = runpy.run_path(sys.argv[2], run_name='installer_home_probe')\n"
        "if not seen and callable(g.get('home')): g['home']()\n"
        "print(json.dumps(seen))")


def seeded(raw: str) -> tuple[Path, Path]:
    a, b = Path(raw) / "named by HOME", Path(raw) / "named by USERPROFILE"
    for folder, tag in ((a, "home"), (b, "profile")):
        (folder / ".claude").mkdir(parents=True)
        (folder / ".claude" / "settings.json").write_text(json.dumps({"hooks": {}, "sentinel": tag}) + "\n")
    return a, b


def start(code: str, path: str, **env: str) -> subprocess.CompletedProcess:
    full = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **env)
    return subprocess.run([sys.executable, "-c", code, str(LIB), str(REPO / path)], env=full,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)


class EveryInstallerTakesTheRule(unittest.TestCase):
    def test_the_inventory_is_what_this_file_expects(self):
        found = moved()
        self.assertGreaterEqual(len(found), 11, found)
        for path in ("skills/pr-release-gate/scripts/install_pr_release_gate.py",
                     "skills/keep-working/install/install_keep_working.py",
                     "hooks/phone/install/install-phone-gate.py"):
            self.assertIn(path, found)

    def test_two_folders_stop_every_installer_before_it_writes(self):
        for path in moved():
            with self.subTest(path), tempfile.TemporaryDirectory() as raw:
                a, b = seeded(raw)
                before = contents(Path(raw))
                done = start(RUN, path, HOME=str(a), USERPROFILE=str(b))
                said = done.stdout[-600:] + done.stderr[-600:]
                # The message, not only an exit code: a crash is not a refusal.
                self.assertIn(hook_entry.SPLIT_HOME, done.stderr, said)
                self.assertEqual(done.returncode, 1, said)
                self.assertEqual(contents(Path(raw)), before)

    def test_one_folder_named_twice_is_the_home_every_installer_takes(self):
        for path in moved():
            with self.subTest(path), tempfile.TemporaryDirectory() as raw:
                a, _ = seeded(raw)
                before = contents(Path(raw))
                done = start(LOAD, path, HOME=str(a), USERPROFILE=str(a))
                said = done.stdout[-600:] + done.stderr[-600:]
                self.assertEqual(done.returncode, 0, said)
                seen = json.loads(done.stdout.strip().splitlines()[-1])
                self.assertTrue(seen, "the installer never asked hook_entry.home()")
                self.assertEqual(set(seen), {str(a)}, said)
                self.assertEqual(contents(Path(raw)), before)

    def test_not_yet_names_only_installers_that_still_need_moving(self):
        for path in sorted(NOT_YET):
            with self.subTest(path):
                self.assertIn(path, installers())
                self.assertNotIn("hook_entry", (REPO / path).read_text(encoding="utf-8"))


def other_ways(source: str) -> list[str]:
    """Each place this code finds the home folder itself instead of asking hook_entry.home()."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr == "home" and ast.unparse(node.value) in ("Path", "pathlib.Path"):
            found.append(ast.unparse(node))
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            first = node.args[0] if node.args else None
            literal = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None
            if name.endswith("expanduser") and literal is not None and literal.startswith("~"):
                found.append(ast.unparse(node))
            elif (name in ("os.getenv", "os.environ.get", "environ.get", "getenv")
                  and literal in ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")):
                found.append(ast.unparse(node))
        elif (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
              and ast.unparse(node.value) in ("os.environ", "environ")
              and isinstance(node.slice, ast.Constant) and node.slice.value in ("HOME", "USERPROFILE")):
            found.append(ast.unparse(node))
    return found


class NoInstallerGuessesTheHome(unittest.TestCase):
    def test_no_moved_installer_finds_the_home_itself(self):
        for path in moved():
            with self.subTest(path):
                source = (REPO / path).read_text(encoding="utf-8")
                self.assertEqual(other_ways(source), [])
                self.assertIn("hook_entry", source)

    def test_the_search_sees_each_way_to_write_it(self):
        for line in ('HOME = Path.home()', 'h = pathlib.Path.home() / "x"', 'HOME = os.path.expanduser("~")',
                     'p = os.path.expanduser("~/.claude/settings.json")', 'h = os.environ["HOME"]',
                     'h = os.environ.get("USERPROFILE")', 'h = os.getenv("HOME", "")'):
            with self.subTest(line):
                self.assertTrue(other_ways(line))
        for line in ('HOME = home()', 'p = Path(out).expanduser()', 'env = {"HOME": home()}',
                     'x = os.environ.get("PATH")', '# Path.home()'):
            with self.subTest(line):
                self.assertFalse(other_ways(line))


class TheRuleItself(unittest.TestCase):
    def ask(self, windows: bool, system: str, **env: str) -> Path:
        """`system` is what Path.home() answers, so each branch is tested on every system."""
        clean = {k: v for k, v in os.environ.items() if k not in ("HOME", "USERPROFILE")}
        with mock.patch.dict(os.environ, dict(clean, **env), clear=True), \
                mock.patch.object(hook_entry, "WINDOWS", windows), \
                mock.patch.object(hook_entry.Path, "home", classmethod(lambda cls: cls(system))):
            return hook_entry.home()

    def test_elsewhere_an_absolute_home_is_the_answer_and_userprofile_is_not_read(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self.assertEqual(self.ask(False, b, HOME=a, USERPROFILE=b), Path(a))

    def test_elsewhere_an_empty_or_relative_home_is_not_used(self):
        with tempfile.TemporaryDirectory() as a:
            self.assertEqual(self.ask(False, a, HOME=""), Path(a))
            self.assertEqual(self.ask(False, a, HOME="relative/home"), Path(a))
            self.assertEqual(self.ask(False, a), Path(a))

    def test_windows_two_folders_stop_and_name_both(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            with self.assertRaises(SystemExit) as stop:
                self.ask(True, b, HOME=a, USERPROFILE=b)
            for part in (hook_entry.SPLIT_HOME, a, b):
                self.assertIn(part, str(stop.exception))

    def test_windows_home_alone_is_not_enough(self):
        # USERPROFILE missing: Windows still has its own answer, and it is not HOME.
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            with self.assertRaises(SystemExit):
                self.ask(True, b, HOME=a)

    def test_windows_a_posix_style_or_relative_home_for_another_folder_stops(self):
        with tempfile.TemporaryDirectory() as b:
            for given in ("/c/Users/somebody-else", "relative/home"):
                with self.subTest(given), self.assertRaises(SystemExit):
                    self.ask(True, b, HOME=given, USERPROFILE=b)

    def test_windows_one_folder_spelled_twice_is_one_folder(self):
        with tempfile.TemporaryDirectory() as a:
            for spelling in (a, a + os.sep, os.path.join(a, "x", "..")):
                with self.subTest(spelling):
                    self.assertEqual(self.ask(True, "elsewhere", HOME=spelling, USERPROFILE=a), Path(a))

    def test_windows_without_home_uses_the_profile(self):
        with tempfile.TemporaryDirectory() as a:
            self.assertEqual(self.ask(True, "elsewhere", USERPROFILE=a), Path(a))
            self.assertEqual(self.ask(True, "elsewhere", USERPROFILE=a, HOME=""), Path(a))
            self.assertEqual(self.ask(True, a), Path(a))

    def test_home_env_moves_both_names(self):
        self.assertEqual(hook_entry.home_env(Path("x")), {"HOME": "x", "USERPROFILE": "x"})


def half_homes(source: str) -> list[str]:
    """Each place this code sets HOME without setting USERPROFILE in the SAME place.

    Judged per place, never per file: a home_env() call in one fixture must not excuse a HOME-only
    fixture elsewhere in the file (review of ddf5b3aa planted exactly that and the file rule passed).
    A dict literal or a call that sets HOME must set USERPROFILE beside it, or spread **home_env(...).
    Assigning os.environ["HOME"] or setenv("HOME", ...) on its own line is always half: use
    mock.patch.dict(os.environ, home_env(folder)), which also puts both names back."""
    def spreads_home_env(values) -> bool:
        return any(isinstance(v, ast.Call) and getattr(v.func, "attr", getattr(v.func, "id", "")) == "home_env"
                   for v in values)
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
            spread = [v for k, v in zip(node.keys, node.values) if k is None]
            if "HOME" in keys and "USERPROFILE" not in keys and not spreads_home_env(spread):
                found.append(ast.unparse(node))
        elif isinstance(node, ast.Call):
            args = {k.arg for k in node.keywords}
            spread = [k.value for k in node.keywords if k.arg is None]
            if "HOME" in args and "USERPROFILE" not in args and not spreads_home_env(spread):
                found.append(ast.unparse(node))
            first = node.args[0] if node.args else None
            if (getattr(node.func, "attr", "") == "setenv" and isinstance(first, ast.Constant)
                    and first.value == "HOME"):
                found.append(ast.unparse(node))
        elif (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
              and isinstance(node.slice, ast.Constant) and node.slice.value == "HOME"):
            found.append(ast.unparse(node))
    return found


class NoInstallerTestMovesHalfAHome(unittest.TestCase):
    def test_a_test_that_names_an_installer_moves_both_names_in_every_place(self):
        # Every installer, NOT_YET included: NOT_YET defers an installer's own move to the home rule,
        # never a test's duty to move both names (UNI-3975: two such tests set HOME alone, unseen).
        names = {Path(p).name for p in installers()} | {Path(p).stem for p in installers()}
        tests = [f for f in tracked() if is_test(f) and f != "hooks/lib/test_installer_home.py"]
        self.assertGreater(len(tests), 100)
        half = {}
        for f in tests:
            text = (REPO / f).read_text(encoding="utf-8", errors="replace")
            if any(n in text for n in names) and half_homes(text):
                half[f] = half_homes(text)
        self.assertEqual(half, {}, "set both names in the same place: {**hook_entry.home_env(folder), ...}")

    def test_the_search_sees_each_way_to_write_it(self):
        for line in ('env = dict(os.environ, HOME=x)', 'env = {"HOME": x}', 'os.environ["HOME"] = x',
                     'monkeypatch.setenv("HOME", x)', 'env.update(HOME=x)',
                     'env.update(HOME=x)  # USERPROFILE, home_env()',
                     'env = {k: v for k, v in e.items() if k not in ("HOME", "USERPROFILE")}; env["HOME"] = x',
                     'env["HOME"] = x; env["USERPROFILE"] = x',
                     'm.setenv("HOME", x); m.setenv("USERPROFILE", x)',
                     # the review's mutant: one fixture HOME-only, another place correct
                     'p = mock.patch.dict(os.environ, {"HOME": h})\nenv = {**home_env(h), "PATH": p}'):
            with self.subTest(line):
                self.assertTrue(half_homes(line))
        for line in ('env = dict(os.environ, HOME=x, USERPROFILE=x)', 'env = dict(os.environ, **home_env(x))',
                     'env = {"HOME": x, "USERPROFILE": x}', 'env = {**home_env(x), "PATH": p}',
                     'p = mock.patch.dict(os.environ, home_env(h))', 'h = os.environ.get("HOME")',
                     'keep = {k: v for k, v in e.items() if k not in ("HOME", "USERPROFILE")}',
                     'HOME = Path.home()', '# HOME only'):
            with self.subTest(line):
                self.assertEqual(half_homes(line), [])


if __name__ == "__main__":
    unittest.main()
