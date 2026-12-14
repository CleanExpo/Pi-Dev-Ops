"""The shared block log: every wired hook writes one line per refusal, and only then.

Run: python hooks/lib/test_block_log.py

Each hook runs as a subprocess with HOME, USERPROFILE, CONTROL_BLOCK_LOG and the fence's
state paths pointed at a temporary directory, so no test reads or writes the real logs,
the real fence or the real HARD_STOP file. Fake credential values are built from repeated
characters at run time; no realistic secret is written in this file.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_log  # noqa: E402

PY = sys.executable
# The hooks under test come FROM THE REGISTER: every in-repo row that refuses tool calls. This test,
# not a reading of the hook's source, is what proves a blocker writes the log (review of 7f1da655: a
# source check passed a run_logged call that never ran). A new blocker row with no refusal probe
# below fails here; a blocker whose run_logged never runs writes no line and fails here.
# NAMED LIMIT K4: a row labelled `refuses: none` is not run here. See hooks/control-register.json.
_REGISTER = json.loads((ROOT / "hooks/control-register.json").read_text(encoding="utf-8"))
_EXTRA_ARGS = {"pr_release_gate": ["hook"], "unite_loop_breaker": ["pre-bash"]}
# A hook that refuses with a JSON `permissionDecision: deny` exits 0; block_log logs that form too.
# The one-line assertion below still proves the refusal happened: no deny, no line.
_REFUSAL_EXIT = {"unite_loop_breaker": 0}
HOOKS = {r["id"]: [ROOT / r["path"], *_EXTRA_ARGS.get(r["id"], [])] for r in _REGISTER["controls"]
         if str(r.get("refuses", "")).startswith("tool-call") and r.get("in_repo") is True}
FAKE_PASSWORD = "Q" * 6 + "7" * 6 + "Z" * 6


def bash(command, **extra):
    return {"tool_name": "Bash", "tool_input": {"command": command}, **extra}


class Box(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="block-log-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "blocks.jsonl"
        fence_dir = self.tmp / "fence"
        fence_dir.mkdir()
        cfg = json.loads((ROOT / "fence/fence.json").read_text(encoding="utf-8"))
        cfg["mode"] = "enforce"
        (fence_dir / "fence.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("CONTROL_BLOCK_LOG", "CLAUDE_TRANSCRIPT_PATH", "CLAUDE_FENCE_BYPASS")}
        self.env.update(HOME=str(self.tmp), USERPROFILE=str(self.tmp), CONTROL_BLOCK_LOG=str(self.log),
                        CLAUDE_FENCE_DIR=str(fence_dir), CLAUDE_HARD_STOP=str(self.tmp / "HARD_STOP"))

    def run_hook(self, name, payload, env=None):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        r = subprocess.run([PY, *map(str, HOOKS[name])], input=text, capture_output=True, text=True,
                           encoding="utf-8", env=env or self.env, cwd=str(self.tmp), timeout=120)
        return r.returncode, r.stderr

    def lines(self, path=None):
        path = path or self.log
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class EveryWiredHookLogsItsRefusals(Box):
    def refusal(self, name):
        if name == "supabase_write_gate":
            return bash('psql "postgres://u@db.example.test/app" -c "drop table t"')
        if name == "cloud_secrets_gate":
            return bash("gh auth token")
        if name == "no_cd_in_bash":
            return bash(f'cd "{self.tmp}" && ls', cwd=str(self.tmp))
        if name == "context_ceiling":
            (self.tmp / ".claude").mkdir(exist_ok=True)
            (self.tmp / ".claude" / "context-ceiling.armed").write_text("", encoding="utf-8")
            transcript = self.tmp / "t.jsonl"
            usage = {"input_tokens": 600000, "output_tokens": 10}
            transcript.write_text(json.dumps({"type": "assistant", "message": {
                "model": "claude-opus-5-5", "usage": usage}}) + "\n", encoding="utf-8")
            return {"tool_name": "WebSearch", "tool_input": {"query": "x"},
                    "transcript_path": str(transcript), "session_id": "s-ceiling"}
        if name == "context_read_guard":
            big = self.tmp / "big.md"
            big.write_bytes(b"x" * (1024 * 1024 + 1))
            return {"tool_name": "Read", "tool_input": {"file_path": str(big)}, "session_id": "s-read"}
        if name == "fence":
            (self.tmp / "HARD_STOP").write_text("test", encoding="utf-8")
            return bash("ls")
        if name == "pr_release_gate":
            return bash("git push origin HEAD")
        if name == "unite_loop_breaker":
            return bash("git push origin $(git branch --show-current)", cwd=str(self.tmp))
        if name == "nexus_storage_guard":  # a new checkout aimed off the SSD is held (Mac internal drive; PC D:)
            target = "D:/blocklog-probe/r" if os.name == "nt" else str(self.tmp / "r")
            return bash("git clo" + "ne https://example.test/r.git " + target, cwd=str(self.tmp),
                        hook_event_name="PreToolUse")  # it serves two events and reads the name
        if name in ("standards_claim_egress_gate", "phone_pretooluse_gate"):
            return "not json"  # both fail closed on it
        self.fail(f"register row {name!r} refuses tool calls but this test has no refusal probe for it")

    def test_one_line_per_refusal_naming_the_hook(self):
        for name in HOOKS:
            with self.subTest(hook=name):
                self.log.unlink(missing_ok=True)
                rc, err = self.run_hook(name, self.refusal(name))
                self.assertEqual(rc, _REFUSAL_EXIT.get(name, 2), err)
                got = self.lines()
                self.assertEqual(len(got), 1, got)
                self.assertEqual(got[0]["hook"], name)
                self.assertEqual(set(got[0]), {"ts", "hook", "rule", "tool", "program", "digest", "length",
                                               "session"})
                self.assertTrue(got[0]["rule"] and "BLOCKED" not in got[0]["rule"], got[0]["rule"])

    def test_powershell_refusals_are_logged_too(self):
        for name, command in (("supabase_write_gate", 'psql "postgres://u@db.example.test/app" -c "drop table t"'),
                              ("pr_release_gate", "git push origin HEAD")):
            with self.subTest(hook=name):
                self.log.unlink(missing_ok=True)
                rc, err = self.run_hook(name, {"tool_name": "PowerShell", "tool_input": {"command": command}})
                self.assertEqual(rc, 2, err)
                self.assertEqual([(x["hook"], x["tool"]) for x in self.lines()], [(name, "PowerShell")])

    def test_an_allowed_command_writes_nothing(self):
        for name, command in (("supabase_write_gate", "ls -la"), ("cloud_secrets_gate", "ls -la"),
                              ("pr_release_gate", "git status"), ("no_cd_in_bash", "ls")):
            with self.subTest(hook=name):
                rc, err = self.run_hook(name, bash(command, cwd=str(self.tmp)))
                self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines(), [])


class WhereTheLineGoes(Box):
    def test_real_log_only_for_a_payload_naming_a_real_transcript(self):
        env = dict(self.env)
        del env["CONTROL_BLOCK_LOG"]
        real = self.tmp / ".claude" / "logs" / "control-blocks.jsonl"
        payload = bash("gh auth token", session_id="s-1")
        self.assertEqual(self.run_hook("cloud_secrets_gate", payload, env)[0], 2)
        self.assertFalse(real.exists(), "a test payload (no transcript) must not reach the real log")
        transcript = self.tmp / "session.jsonl"
        transcript.write_text("{}\n", encoding="utf-8")
        payload["transcript_path"] = str(transcript)
        self.assertEqual(self.run_hook("cloud_secrets_gate", payload, env)[0], 2)
        self.assertEqual([x["session"] for x in self.lines(real)], ["s-1"])

    def test_a_log_that_cannot_be_written_never_changes_the_decision(self):
        env = dict(self.env, CONTROL_BLOCK_LOG=str(self.tmp))  # a directory: open() fails
        rc, err = self.run_hook("pr_release_gate", bash("git push origin HEAD"), env)
        self.assertEqual(rc, 2)
        self.assertIn("block log not written", err)
        rc, err = self.run_hook("pr_release_gate", bash("git status"), env)
        self.assertEqual(rc, 0, err)


class WhatTheLineHolds(Box):
    def test_no_command_text_reaches_the_log_from_a_real_hook(self):
        """Grill 18 round 6: the record holds no argument words. A hook's reason can quote the
        command (pr_release_gate prints the substitution it refused), so the rule is scrubbed too."""
        cases = (
            ("supabase_write_gate", f'psql "postgres://agent:{FAKE_PASSWORD}@db.example.test:5432/app" '
                                    '-c "delete from audit_rows where id > 0"'),
            ("pr_release_gate", f"echo $(git push origin {FAKE_PASSWORD})"),
            ("pr_release_gate", f"git push https://agent:{FAKE_PASSWORD}@example.test/r.git HEAD"),
        )
        for name, command in cases:
            with self.subTest(hook=name, command=command[:12]):
                self.log.unlink(missing_ok=True)
                rc, err = self.run_hook(name, bash(command))
                self.assertEqual(rc, 2, err)
                (line,) = self.lines()
                text = json.dumps(line)
                for piece in (FAKE_PASSWORD[:6], FAKE_PASSWORD[6:12], FAKE_PASSWORD[12:], "audit_rows",
                              "example.test", "origin"):
                    self.assertNotIn(piece, text)
                self.assertEqual(line["digest"], hashlib.sha256(command.encode()).hexdigest())
                self.assertEqual(line["length"], len(command))

    def test_an_unreadable_payload_is_logged_by_its_own_digest(self):
        rc, _ = self.run_hook("pr_release_gate", "not json at all")
        self.assertEqual(rc, 2)
        (line,) = self.lines()
        self.assertEqual(line["program"], "")
        self.assertEqual(line["length"], len("not json at all"))
        self.assertEqual(line["digest"], hashlib.sha256(b"not json at all").hexdigest())


class ProgramDigestLengthOnly(unittest.TestCase):
    """Rounds 2-5 found a new credential shape each time a word of the command was kept (redaction
    patterns, then a public-word allow-list). The record now keeps no argument words: only the
    program's own file name, the sha256 of the whole command and its length."""

    def entry(self, command, reason="r"):
        return block_log.entry("t", {"tool_input": {"command": command}}, reason)

    def test_the_program_is_the_first_words_file_name(self):
        cases = {
            "git push origin x": "git",
            "  /usr/bin/psql -c x": "psql",
            '"C:\\Program Files\\PostgreSQL\\bin\\psql.exe" -c x': "psql.exe",
            "'./node_modules/.bin/supabase' db push": "supabase",
            f"PGPASSWORD={FAKE_PASSWORD} psql x": "_",
            "& 'C:\\x\\psql.exe' -c x": "_",
            "$(cat f) push": "_",
            "": "",
        }
        for command, program in cases.items():
            with self.subTest(command=command[:20]):
                self.assertEqual(self.entry(command)["program"], program)

    def test_no_argument_word_reaches_the_record(self):
        long_password = "Q" * 150
        cases = {
            "github token": "run --flag " + "gh" + "p_" + "X" * 36,
            "stripe key": "run --flag " + "sk" + "_live_" + "0" * 24,
            "named secret": f"DB_PASSWORD={FAKE_PASSWORD} ./run",
            "bearer": f"curl -H 'Authorization: Bearer {FAKE_PASSWORD}' x",
            "basic auth": "curl -H 'Authorization: Basic " + "dXNlcjpw" + "YXNz' x",
            "url password holding @": f"psql postgresql://postgres:x@{FAKE_PASSWORD}@db.example.test/app",
            "url password, %40": f"psql postgresql://agent:{FAKE_PASSWORD}%40db.example.test/app",
            "url with no @": f"psql postgresql://agent:{FAKE_PASSWORD}",
            "long command": f"psql postgresql://postgres:{long_password}{'x' * 20000}@db.example.test/app",
            "short flag with value": f"mysql -p{FAKE_PASSWORD} -h h",
            "a public word as the value (review of db611864)": "curl -H 'Authorization: Bearer token' x",
            "a command word as the value (K3 limit of a2de0e49)": "psql push",
        }
        for name, command in cases.items():
            with self.subTest(shape=name):
                record = self.entry(command)
                self.assertEqual(set(record), {"ts", "hook", "rule", "tool", "program", "digest",
                                               "length", "session"})
                text = json.dumps({k: v for k, v in record.items() if k != "program"})
                for piece in (FAKE_PASSWORD[:6], FAKE_PASSWORD[6:12], FAKE_PASSWORD[12:], "QQQQ",
                              "XXXX", "0000", "dXNl", "YXNz", "token", "Bearer", "push"):
                    self.assertNotIn(piece, text)
                self.assertEqual(record["length"], len(command))
                self.assertEqual(record["digest"], hashlib.sha256(command.encode()).hexdigest())

    def test_a_reason_that_quotes_the_command_loses_the_quoted_text(self):
        command = f"git push https://agent:{FAKE_PASSWORD}@example.test/r.git HEAD"
        for reason in (f"PR release gate BLOCKED: refused {command}",
                       f"PR release gate BLOCKED: password {FAKE_PASSWORD} in a remote URL",
                       "PR release gate BLOCKED: host example.test is not allowed",
                       f"PR release gate BLOCKED: lowercased copy {command.lower()}"):
            with self.subTest(reason=reason[:40]):
                rule = self.entry(command, reason)["rule"].lower()
                for piece in (FAKE_PASSWORD[:6], FAKE_PASSWORD[6:12], FAKE_PASSWORD[12:], "example.test"):
                    self.assertNotIn(piece.lower(), rule)

    def test_a_fixed_reason_stays_whole(self):
        self.assertEqual(self.entry("git push origin x",
                                    "PR release gate BLOCKED: malformed hook payload")["rule"],
                         "malformed hook payload")


class RuleIds(unittest.TestCase):
    def test_variable_parts_do_not_split_a_rule(self):
        a = block_log.rule_from_reason(
            "Supabase write gate BLOCKED: `bash` is fed a command this gate cannot read (stdin)")
        b = block_log.rule_from_reason(
            "Supabase write gate BLOCKED: `cmd` is fed a command this gate cannot read (stdin)")
        self.assertEqual(a, b)
        self.assertEqual(block_log.rule_from_reason("phone-companion: BLOCKED - payload unreadable"),
                         "payload unreadable")

    def test_different_reasons_stay_different(self):
        self.assertNotEqual(block_log.rule_from_reason("PR release gate BLOCKED: malformed hook payload"),
                            block_log.rule_from_reason("PR release gate BLOCKED: missing hook command"))


if __name__ == "__main__":
    unittest.main()
