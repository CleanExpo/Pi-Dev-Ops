#!/usr/bin/env python3
"""A4: installer tests for install_skill_usage.py. Every test uses a fixture HOME.

Run: python3 skills/skill-selector/install/test_install_skill_usage.py
"""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.join(HERE, "install_skill_usage.py")
HOOK_SRC = os.path.normpath(os.path.join(HERE, "..", "hooks", "skill_usage.mjs"))
ENV_CANARY = "CANARY_env_value_z9"
# No verdict depends on how fast this machine is (UNI-3686). HANG is the one wall-clock limit that
# remains, a harness limit above the installer's own 90 s one: only a stuck process reaches it.
HANG = 300  # seconds
THIRD_PARTY = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo third-party"}]}


def load(home):
    os.environ["HOME"] = home
    spec = importlib.util.spec_from_file_location("install_skill_usage", INSTALLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Fixture(unittest.TestCase):
    def setUp(self):
        self._home = os.environ.get("HOME")
        self.home = tempfile.mkdtemp(prefix="isu-home-")
        hooks = os.path.join(self.home, ".claude", "skills", "skill-selector", "hooks")
        os.makedirs(hooks)
        shutil.copy(HOOK_SRC, hooks)
        self.hook = os.path.join(hooks, "skill_usage.mjs")
        self.settings = os.path.join(self.home, ".claude", "settings.json")
        with open(self.settings, "w") as f:
            json.dump({"env": {"SOME_TOKEN": ENV_CANARY}, "model": "x",
                       "hooks": {"PostToolUse": [THIRD_PARTY]}}, f, indent=2)
        os.chmod(self.settings, 0o600)
        self.mod = load(self.home)

    def tearDown(self):
        if self._home is not None:
            os.environ["HOME"] = self._home
        shutil.rmtree(self.home, ignore_errors=True)

    def run_cli(self, *args, env_extra=None, timeout=HANG):
        env = {"HOME": self.home, "PATH": os.environ.get("PATH", "")}
        env.update(env_extra or {})
        return subprocess.run([sys.executable, INSTALLER, *args], capture_output=True, text=True, env=env,
                              timeout=timeout)

    def data(self):
        with open(self.settings) as f:
            return json.load(f)

    def marked(self, data):
        return {ev: [e for e in (data.get("hooks") or {}).get(ev, []) if self.mod.is_marked(e)]
                for ev in self.mod.EVENTS}


class TestInstaller(Fixture):
    def test_install_edit_remove_keeps_third_party_and_mode(self):
        before = self.data()
        r = self.run_cli("--apply")
        self.assertEqual(r.returncode, 0, r.stderr)
        after = self.data()
        self.assertTrue(all(len(v) == 1 for v in self.marked(after).values()))
        after["hooks"].setdefault("PreToolUse", []).append({"hooks": [{"type": "command", "command": "echo later"}]})
        with open(self.settings, "w") as f:
            json.dump(after, f)
        r = self.run_cli("--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        final = self.data()
        self.assertTrue(all(len(v) == 0 for v in self.marked(final).values()))
        self.assertIn(THIRD_PARTY, final["hooks"]["PostToolUse"])
        self.assertEqual(final["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "echo later")
        self.assertEqual({k: v for k, v in final.items() if k != "hooks"},
                         {k: v for k, v in before.items() if k != "hooks"})
        self.assertNotIn("PostToolUseFailure", final["hooks"])
        self.assertNotIn("SessionStart", final["hooks"])
        self.assertEqual(stat.S_IMODE(os.stat(self.settings).st_mode), 0o600)

    def test_apply_twice_is_one_entry_per_event(self):
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        r = self.run_cli("--apply")
        self.assertEqual(r.returncode, 0)
        self.assertIn("nothing to do", r.stdout)
        m = self.marked(self.data())
        self.assertEqual(sorted(m), ["PostToolUse", "PostToolUseFailure", "SessionStart"])
        self.assertTrue(all(len(v) == 1 for v in m.values()))
        self.assertEqual(m["PostToolUse"][0]["matcher"], "Skill")
        self.assertEqual(m["PostToolUseFailure"][0]["matcher"], "Skill")
        self.assertEqual(self.run_cli("--remove").returncode, 0)
        self.assertTrue(all(len(v) == 0 for v in self.marked(self.data()).values()))

    def test_mutation_between_read_and_replace_aborts_unchanged(self):
        with open(self.settings, "rb") as f:
            original = f.read()
        mutated = original.replace(b'"model": "x"', b'"model": "y"')

        def mutate():
            with open(self.settings, "wb") as f:
                f.write(mutated)

        hook = self.mod.resolve_hook(None)
        self.assertEqual(self.mod.cmd_apply(hook, before_replace=mutate), 3)
        with open(self.settings, "rb") as f:
            self.assertEqual(f.read(), mutated)
        self.assertFalse([p for p in os.listdir(os.path.dirname(self.settings)) if p.endswith(".tmp")])

    def test_env_canary_never_printed(self):
        for args in (("--apply",), ("--check",), ("--remove",)):
            r = self.run_cli(*args)
            self.assertNotIn(ENV_CANARY, r.stdout + r.stderr, args)

    def test_hook_path_outside_claude_refused(self):
        outside = os.path.join(self.home, "elsewhere.mjs")
        shutil.copy(self.hook, outside)
        r = self.run_cli("--apply", "--hook", outside)
        self.assertEqual(r.returncode, 2)
        self.assertIn("refused", r.stderr)
        self.assertEqual(self.marked(self.data())["PostToolUse"], [])
        link = os.path.join(self.home, ".claude", "link.mjs")
        os.symlink(outside, link)
        self.assertEqual(self.run_cli("--apply", "--hook", link).returncode, 2)

    def test_apply_writes_probe_then_installed_events(self):
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        events = [r["event"] for r in self.mod.log_records()]
        self.assertEqual(events, ["install_probe", "installed"])
        self.assertEqual(self.run_cli("--check").returncode, 0)

    def test_check_static_exit_codes(self):
        self.assertEqual(self.run_cli("--check").returncode, 1)
        self.run_cli("--apply")
        self.assertEqual(self.run_cli("--check").returncode, 0)
        with open(self.hook, "a") as f:
            f.write("\n// changed\n")
        self.assertEqual(self.run_cli("--check").returncode, 1)
        os.chmod(self.settings, 0)
        try:
            if os.access(self.settings, os.R_OK):
                self.skipTest("running as a user that ignores file modes")
            self.assertEqual(self.run_cli("--check").returncode, 2)
        finally:
            os.chmod(self.settings, 0o600)

    def stub(self, body):
        p = os.path.join(self.home, "claude-stub")
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)
        return p

    def test_default_check_makes_no_model_call(self):
        flag = os.path.join(self.home, "model-called")
        stub = self.stub(f'touch "{flag}"; echo "{{}}"')
        self.run_cli("--apply")
        r = self.run_cli("--check", env_extra={"SKILL_USAGE_CLAUDE": stub})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_cli(env_extra={"SKILL_USAGE_CLAUDE": stub})
        self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(flag))
        r = self.run_cli("--check", "--live", env_extra={"SKILL_USAGE_CLAUDE": stub})
        self.assertTrue(os.path.exists(flag), "positive control: --live does call the model")

    def test_live_check_times_out_with_exit_2(self):
        self.run_cli("--apply")
        # The stub never ends by itself, so an installer that came back at all was stopped by its
        # own limit; one with no limit is stopped by HANG, run_cli raises, and this test errors.
        stub = self.stub("exec sleep 86400")
        r = self.run_cli("--check", "--live", env_extra={"SKILL_USAGE_CLAUDE": stub})
        self.assertEqual(r.returncode, 2)
        self.assertIn("exceeded", r.stderr)


class TestOwnership(Fixture):
    def test_mixed_entry_keeps_its_other_hook(self):
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        d = self.data()
        mine = [e for e in d["hooks"]["SessionStart"] if self.mod.is_marked(e)][0]
        mine["hooks"].append({"type": "command", "command": "echo keep-me"})
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        cmds = [h["command"] for e in self.data()["hooks"]["SessionStart"] for h in e["hooks"]]
        self.assertIn("echo keep-me", cmds)
        self.assertEqual(self.run_cli("--remove").returncode, 0)
        cmds = [h["command"] for e in self.data()["hooks"].get("SessionStart", []) for h in e["hooks"]]
        self.assertEqual(cmds, ["echo keep-me"])

    def test_foreign_hook_mentioning_the_marker_survives(self):
        foreign = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo skill-usage-telemetry"}]}
        d = self.data()
        d["hooks"]["PostToolUse"].append(foreign)
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        self.assertIn(foreign, self.data()["hooks"]["PostToolUse"])
        self.assertEqual(self.run_cli("--remove").returncode, 0)
        self.assertIn(foreign, self.data()["hooks"]["PostToolUse"])

    def test_foreign_same_suffix_hook_in_another_tree_survives(self):
        """Review round 2: a hook at another tree's skills/skill-selector/hooks/skill_usage.mjs."""
        other = os.path.join(self.home, "foreign", "skills", "skill-selector", "hooks")
        os.makedirs(other)
        shutil.copy(self.hook, other)
        cmd = f'"/usr/bin/node" "{os.path.join(other, "skill_usage.mjs")}" # skill-usage-telemetry'
        foreign_pre = {"matcher": "Bash", "hooks": [{"type": "command", "command": cmd}]}
        foreign_post = {"matcher": "Skill", "hooks": [{"type": "command", "command": cmd}]}
        d = self.data()
        d["hooks"]["PreToolUse"] = [foreign_pre]
        d["hooks"]["PostToolUse"].append(foreign_post)
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.run_cli("--remove").returncode, 0)
        self.assertEqual(self.data()["hooks"]["PreToolUse"], [foreign_pre])
        self.assertIn(foreign_post, self.data()["hooks"]["PostToolUse"])
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        self.assertEqual(self.run_cli("--remove").returncode, 0)
        self.assertEqual(self.data()["hooks"]["PreToolUse"], [foreign_pre])
        self.assertIn(foreign_post, self.data()["hooks"]["PostToolUse"])

    def test_owned_hook_under_an_unmanaged_event_is_left_alone(self):
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        d = self.data()
        mine = [e for e in d["hooks"]["SessionStart"] if self.mod.is_marked(e)][0]
        d["hooks"]["Stop"] = [json.loads(json.dumps(mine))]
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.run_cli("--remove").returncode, 0)
        self.assertEqual(len(self.data()["hooks"]["Stop"]), 1)

    def test_check_compares_whole_entries(self):
        self.run_cli("--apply")
        d = self.data()
        for e in d["hooks"]["PostToolUse"]:
            if self.mod.is_marked(e):
                e["hooks"][0]["timeout"] = 600
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.run_cli("--check").returncode, 1)
        self.assertEqual(self.run_cli("--apply").returncode, 0, "apply repairs the drifted entry")
        self.assertEqual(self.run_cli("--check").returncode, 0)

    def test_apply_without_installed_record_records_it(self):
        self.assertEqual(self.run_cli("--apply").returncode, 0)
        for name in os.listdir(self.mod.state_dir()):
            if name.endswith(".jsonl"):
                os.unlink(os.path.join(self.mod.state_dir(), name))
        self.assertEqual(self.run_cli("--check").returncode, 1)
        r = self.run_cli("--apply")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_cli("--check").returncode, 0)

    def test_apply_fails_when_installed_event_is_not_recorded(self):
        self.mod.run_hook_real = self.mod.run_hook
        self.mod.run_hook = lambda hook, event, sid: (self.mod.run_hook_real(hook, event, sid)
                                                      if event != "Installed" else True)
        self.assertEqual(self.mod.cmd_apply(self.mod.resolve_hook(None)), 2)


class TestRed(Fixture):
    """The A4 guards fail on a build without them."""

    def test_red_no_hash_recheck_overwrites_concurrent_edit(self):
        mod = self.mod
        original_write = mod.write_settings

        def unsafe(raw_before, data, before_replace=None):
            if before_replace:
                before_replace()
            with open(mod.settings_path(), "w") as f:
                json.dump(data, f)
            return True

        mod.write_settings = unsafe
        mutated_marker = '"model": "y"'

        def mutate():
            with open(self.settings) as f:
                s = f.read()
            with open(self.settings, "w") as f:
                f.write(s.replace('"model": "x"', mutated_marker))

        try:
            mod.cmd_apply(mod.resolve_hook(None), before_replace=mutate)
        finally:
            mod.write_settings = original_write
        with open(self.settings) as f:
            self.assertNotIn(mutated_marker, f.read(), "the unsafe build loses the concurrent edit")

    def test_red_substring_ownership_drops_a_foreign_hook(self):
        """marker-collision: the old rule (marker anywhere in the text) owned a foreign hook."""
        foreign = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo skill-usage-telemetry"}]}
        self.mod.owns = lambda h: isinstance(h, dict) and self.mod.MARKER in str(h.get("command", ""))
        d = self.data()
        d["hooks"]["PostToolUse"].append(foreign)
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.mod.cmd_apply(self.mod.resolve_hook(None))
        self.assertNotIn(foreign, self.data()["hooks"]["PostToolUse"], "the substring build drops it")

    def test_red_suffix_ownership_drops_a_foreign_tree_hook(self):
        """marker-collision, round 2: the suffix rule owned a hook in another tree."""
        import re as _re
        suffix = _re.compile(r'^"[^"]+" "[^"]*' + _re.escape(os.sep + self.mod.HOOK_REL) + r'" # '
                             + _re.escape(self.mod.MARKER) + r"$")
        self.mod.owns = lambda h: isinstance(h, dict) and bool(suffix.match(str(h.get("command", ""))))
        cmd = '"/usr/bin/node" "/tmp/foreign/skills/skill-selector/hooks/skill_usage.mjs" # skill-usage-telemetry'
        foreign = {"matcher": "Skill", "hooks": [{"type": "command", "command": cmd}]}
        d = self.data()
        d["hooks"]["PostToolUse"].append(foreign)
        with open(self.settings, "w") as f:
            json.dump(d, f)
        self.mod.cmd_remove()
        self.assertNotIn(foreign, self.data()["hooks"]["PostToolUse"], "the suffix build drops it")

    def test_red_static_check_trusts_commands_only(self):
        """false-installed-status: comparing commands alone passes an entry with the wrong matcher."""
        self.run_cli("--apply")
        d = self.data()
        for e in d["hooks"]["PostToolUse"]:
            if self.mod.is_marked(e):
                e["matcher"] = "Bash"
        with open(self.settings, "w") as f:
            json.dump(d, f)
        cmds = lambda data, ev: [h["command"] for e in data["hooks"].get(ev, []) if self.mod.is_marked(e)
                                 for h in e["hooks"]]
        hook = self.mod.resolve_hook(None)
        old_rule_passes = all(cmds(d, ev) == [self.mod.command_for(hook)] for ev in self.mod.EVENTS)
        self.assertTrue(old_rule_passes, "the commands-only rule calls this installed")
        self.assertEqual(self.run_cli("--check").returncode, 1, "the whole-entry rule does not")

    def test_red_unmarked_remove_deletes_third_party(self):
        self.mod.owns = lambda h: True
        self.mod.cmd_remove()
        self.assertNotIn(THIRD_PARTY, (self.data().get("hooks") or {}).get("PostToolUse", []))


if __name__ == "__main__":
    unittest.main(verbosity=1)
