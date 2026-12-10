#!/usr/bin/env python3
"""Offline tests for system_state.py and install_system_state.py.

Every external command (gh, ssh, git) goes through system_state.RUN, which these tests
replace with a stub. Nothing here touches the network, the Mini or the real
~/.claude/settings.json.

    python3 skills/system-state/tests/test_system_state.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ss = _load("system_state", SKILL / "scripts" / "system_state.py")
inst = _load("install_system_state", SKILL / "install" / "install_system_state.py")

CHECKLIST = ("1) read SYSTEM_STATE.md (where we are, what's in flight, WIP limits), "
             "2) read the skills index/AGENTS.md, 3) read the lessons file, "
             "4) check the blocked queue, 5) then start the task.")


def section(text: str, title: str) -> str:
    """The body of one '## <title>' section, up to the next '## '."""
    start = text.index("## " + title)
    rest = text[start + 3:]
    end = rest.find("\n## ")
    return rest if end < 0 else rest[:end]


class Env(unittest.TestCase):
    """A temp world: board file, ledger, work root and claude home, all local."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.board = t / "jobs.json"
        self.ledger = t / "ledger.json"
        self.work = t / "agent-work"
        self.work.mkdir()
        self.home = t / "claude"
        (self.home / "skills").mkdir(parents=True)
        (self.home / "rules").mkdir()
        for p in ("skills/index.md", "AGENTS.md", "rules/lessons.md"):
            (self.home / p).write_text("x")
        self.board.write_text(json.dumps({"jobs": []}))
        self.ledger.write_text(json.dumps({"attempts": {}}))
        self.calls = []
        self.responses = {}  # key -> (rc, out, err)
        self._old_run = ss.RUN
        ss.RUN = self.fake_run

    def tearDown(self):
        ss.RUN = self._old_run
        self.tmp.cleanup()

    def fake_run(self, cmd, timeout):
        self.calls.append(cmd)
        joined = " ".join(cmd)
        for key, resp in self.responses.items():
            if key in joined:
                return resp
        return (0, "[]", "")

    def args(self, *extra):
        return ["--stdout", "--board-file", str(self.board), "--ledger", str(self.ledger),
                "--work-root", str(self.work), "--claude-home", str(self.home),
                "--machine", "MacBook", *extra]

    def gen(self, *extra):
        return ss.generate(ss.parse_args(self.args(*extra)))


class TestUnavailable(Env):
    def test_failed_gh_renders_unavailable_not_empty(self):
        self.responses["search prs"] = (1, "", "gh: not logged in")
        text = self.gen()
        body = section(text, "Open PRs")
        self.assertIn("UNAVAILABLE:", body)
        self.assertIn("not logged in", body)
        self.assertNotIn("None", body)
        self.assertIn("UNAVAILABLE:", section(text, "Merged in last 48h"))

    def test_empty_but_successful_read_says_none_explicitly(self):
        # Control for the test above: a clean empty read is a stated fact, not a blank.
        body = section(self.gen(), "Open PRs")
        self.assertNotIn("UNAVAILABLE", body)
        self.assertIn("None", body)

    def test_unparseable_gh_output_is_unavailable(self):
        self.responses["search prs"] = (0, "not json", "")
        self.assertIn("UNAVAILABLE:", section(self.gen(), "Open PRs"))

    def test_missing_ledger_is_unavailable(self):
        self.ledger.unlink()
        self.assertIn("UNAVAILABLE:", section(self.gen(), "Blocked queue"))

    def test_corrupt_board_is_unavailable(self):
        self.board.write_text("{broken")
        self.assertIn("UNAVAILABLE:", section(self.gen(), "Board (in flight)"))

    def test_missing_work_root_is_unavailable(self):
        self.work.rmdir()
        self.assertIn("UNAVAILABLE:", section(self.gen(), "Local work folders"))

    def test_missing_pointer_file_is_flagged(self):
        (self.home / "rules" / "lessons.md").unlink()
        self.assertIn("UNAVAILABLE", section(self.gen(), "Read next"))


class TestContent(Env):
    def test_checklist_header_present_verbatim(self):
        text = self.gen()
        self.assertIn(CHECKLIST, text)
        self.assertIn("Generated:", text)
        self.assertIn("Machine:", text)

    def test_open_prs_rendered_with_merge_state(self):
        self.responses["search prs"] = (0, json.dumps([{
            "number": 12, "title": "Fix thing", "isDraft": False,
            "createdAt": "2026-11-19T00:00:00Z", "url": "https://github.com/CleanExpo/X/pull/12",
            "repository": {"nameWithOwner": "CleanExpo/X"}}]), "")
        self.responses["pr view"] = (0, json.dumps({"mergeStateStatus": "CLEAN",
                                                     "headRefOid": "abcdef1234567890"}), "")
        body = section(self.gen(), "Open PRs")
        self.assertIn("CleanExpo/X#12", body)
        self.assertIn("CLEAN", body)
        self.assertIn("abcdef1", body)

    def test_blockers_listed_from_ledger(self):
        self.ledger.write_text(json.dumps({"attempts": {
            "r::git push::auth": {"repo": "r", "cmd": "git push", "cls": "auth", "fails": 2,
                                  "first_ts": 1, "last_ts": 2, "resolved": None},
            "r::done::x": {"repo": "r", "cmd": "done", "cls": "x", "fails": 3,
                           "first_ts": 1, "last_ts": 2, "resolved": 5}}}))
        body = section(self.gen(), "Blocked queue")
        self.assertIn("git push", body)
        self.assertNotIn("`done`", body)
        self.assertIn("1 open", body)

    def test_secrets_redacted_from_ledger_commands(self):
        self.ledger.write_text(json.dumps({"attempts": {"k": {
            "repo": "r", "cmd": "GH_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123 gh pr create",
            "cls": "auth", "fails": 1, "first_ts": 1, "last_ts": 2}}}))
        body = section(self.gen(), "Blocked queue")
        self.assertNotIn("ghp_abcdefghijklmnop", body)


class TestWip(Env):
    def board_with(self, n_doing):
        jobs = [{"id": "J%d" % i, "title": "t%d" % i, "status": "doing",
                 "claimed_by": "MacBook claude s%d" % i} for i in range(n_doing)]
        jobs.append({"id": "M1", "title": "mini job", "status": "doing", "claimed_by": "Mini lead"})
        jobs.append({"id": "T1", "title": "todo", "status": "todo"})
        self.board.write_text(json.dumps({"jobs": jobs}))

    def test_over_limit_flagged(self):
        self.board_with(4)
        body = section(self.gen("--wip-limit", "3"), "Board (in flight)")
        self.assertIn("OVER LIMIT", body)
        self.assertIn("4/3", body)

    def test_at_limit_not_flagged(self):
        self.board_with(3)
        body = section(self.gen("--wip-limit", "3"), "Board (in flight)")
        self.assertNotIn("OVER LIMIT", body)
        self.assertNotIn("Mini lead", body.split("Doing on this machine")[-1])

    def test_limit_configurable(self):
        self.board_with(2)
        self.assertIn("OVER LIMIT", section(self.gen("--wip-limit", "1"), "Board (in flight)"))


class TestExitCode(Env):
    def test_written_file_exits_zero(self):
        out = Path(self.tmp.name) / "STATE.md"
        argv = [a for a in self.args() if a != "--stdout"] + ["--out", str(out)]
        self.assertEqual(ss.main(argv), 0)
        self.assertIn(CHECKLIST, out.read_text())

    def test_unwritable_out_exits_nonzero(self):
        out = Path(self.tmp.name) / "no-such-dir" / "deeper" / "STATE.md"
        (Path(self.tmp.name) / "no-such-dir").write_text("a file, not a dir")
        argv = [a for a in self.args() if a != "--stdout"] + ["--out", str(out)]
        self.assertNotEqual(ss.main(argv), 0)


class TestInstaller(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Path(self.tmp.name) / "settings.json"
        self.original = {
            "env": {"A": "1"},
            "permissions": {"allow": ["Bash(git show *)"]},
            "hooks": {
                "SessionStart": [{"hooks": [{"type": "command", "command": "echo other"}]}],
                "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}],
            },
        }
        self.settings.write_text(json.dumps(self.original, indent=2))

    def tearDown(self):
        self.tmp.cleanup()

    def ours(self, data):
        return [h for g in data["hooks"]["SessionStart"] for h in g.get("hooks", [])
                if inst.MARKER in h.get("command", "")]

    def test_idempotent_and_preserves_other_keys(self):
        self.assertEqual(inst.install(self.settings), 0)
        first = self.settings.read_text()
        self.assertEqual(inst.install(self.settings), 0)
        self.assertEqual(self.settings.read_text(), first, "second run changed the file")
        data = json.loads(first)
        self.assertEqual(len(self.ours(data)), 1)
        self.assertEqual(data["env"], self.original["env"])
        self.assertEqual(data["permissions"], self.original["permissions"])
        self.assertEqual(data["hooks"]["Stop"], self.original["hooks"]["Stop"])
        self.assertIn({"hooks": [{"type": "command", "command": "echo other"}]},
                      data["hooks"]["SessionStart"])
        hook = self.ours(data)[0]
        self.assertIn("--hook", hook["command"])
        self.assertLessEqual(hook["timeout"], 90)

    def test_backup_written_before_change(self):
        inst.install(self.settings)
        backups = [p for p in Path(self.tmp.name).iterdir() if ".bak-system-state-" in p.name]
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), self.original)

    def test_unparseable_settings_refused_untouched(self):
        self.settings.write_text("{not json")
        self.assertNotEqual(inst.install(self.settings), 0)
        self.assertEqual(self.settings.read_text(), "{not json")

    def test_missing_settings_created(self):
        self.settings.unlink()
        self.assertEqual(inst.install(self.settings), 0)
        self.assertEqual(len(self.ours(json.loads(self.settings.read_text()))), 1)


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
