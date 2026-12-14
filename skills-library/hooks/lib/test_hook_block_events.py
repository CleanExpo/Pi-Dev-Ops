"""hook_block_events.record(): constants only, one short line, and it can never get in a hook's way."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_block_events as events  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "hook-block-report" / "scripts"))
import block_event_golden as golden  # noqa: E402

# A key-SHAPED marker (letters, digits, underscore), assembled at run time so no
# key-shaped literal is committed (UNI-3814). FAKE0000 is the distinct piece the
# tests look for in the log.
FAKE_LIVE_KEY = "sk" + "_live_" + "FAKE" + "0" * 20


class Record(unittest.TestCase):
    def setUp(self):
        events.reset()
        self.tmp = golden.tempdir()
        self.addCleanup(self.tmp.cleanup)
        env = {"HOOK_BLOCK_LOG_DIR": self.tmp.name}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDE_SESSION_ID", None)

    def lines(self):
        files = list(Path(self.tmp.name).glob("*.jsonl"))
        self.assertLessEqual(len(files), 1)
        return [json.loads(x) for f in files for x in f.read_text(encoding="utf-8").splitlines()]

    def test_one_line_with_exactly_the_five_fields_in_a_month_file(self):
        events.record("pr-release-gate", "multiline-git")
        (only,) = self.lines()
        self.assertEqual(set(only), {"ts", "hook", "reason", "session", "host"})
        self.assertEqual((only["hook"], only["reason"], only["session"]), ("pr-release-gate", "multiline-git", None))
        self.assertRegex(only["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertRegex(next(Path(self.tmp.name).glob("*.jsonl")).name, r"^\d{4}-\d\d\.jsonl$")
        self.assertEqual(events.events_recorded(), 1)

    def test_session_is_stored_only_as_a_one_way_digest(self):
        events.note_payload({"session_id": "abc-123"})
        events.record("h", "r")
        with mock.patch.dict(os.environ, {"CLAUDE_SESSION_ID": "env-9"}):
            events.record("h", "r")
        first, second = [x["session"] for x in self.lines()]
        self.assertRegex(first, r"^s-[0-9a-f]{16}$")
        self.assertRegex(second, r"^s-[0-9a-f]{16}$")
        self.assertNotEqual(first, second)
        self.assertNotIn("abc-123", Path(next(Path(self.tmp.name).glob("*.jsonl"))).read_text())

    def test_a_credential_shaped_session_id_never_reaches_the_log(self):
        secret = FAKE_LIVE_KEY
        events.note_payload({"session_id": secret})
        events.record("h", "r")
        with mock.patch.dict(os.environ, {"CLAUDE_SESSION_ID": secret + "x"}):
            events.record("h", "r")
        raw = next(Path(self.tmp.name).glob("*.jsonl")).read_text()
        self.assertNotIn("sk_live", raw)
        self.assertNotIn("FAKE0000", raw)

    def test_data_in_an_id_is_not_stored(self):
        secret = FAKE_LIVE_KEY
        events.record("git push --force " + secret, "/home/user/" + secret)
        (only,) = self.lines()
        self.assertEqual((only["hook"], only["reason"]), ("bad-id", "bad-id"))
        self.assertNotIn(secret, next(Path(self.tmp.name).glob("*.jsonl")).read_text())

    def test_a_line_is_under_512_bytes_and_written_in_one_call(self):
        events.note_payload({"session_id": "s" * 64})
        with mock.patch.object(events.socket, "gethostname", return_value="h" * 400):
            with mock.patch("os.write", wraps=os.write) as write:
                events.record("h" * 48, "r" * 48)
        self.assertEqual(write.call_count, 1)
        size = len(next(Path(self.tmp.name).glob("*.jsonl")).read_bytes())
        self.assertLess(size, 512)

    def test_it_never_raises_when_the_folder_cannot_be_made(self):
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x")
        with mock.patch.dict(os.environ, {"HOOK_BLOCK_LOG_DIR": str(blocker / "sub")}):
            self.assertIsNone(events.record("h", "r"))

    def test_it_never_raises_whatever_breaks(self):
        for target in ("os.open", "os.write", "json.dumps"):
            with self.subTest(target), mock.patch(target, side_effect=RuntimeError("boom")):
                self.assertIsNone(events.record("h", "r"))
        with mock.patch.object(events, "_directory", side_effect=RuntimeError("boom")):
            self.assertIsNone(events.record("h", "r"))
        self.assertIsNone(events.note_payload(object()))

    def test_a_failed_write_is_counted_beside_the_log(self):
        real = os.write
        calls = []

        def fail_the_first(fd, data):
            calls.append(data)
            if len(calls) == 1:
                raise OSError("disk full")
            return real(fd, data)

        with mock.patch("os.write", side_effect=fail_the_first):
            events.record("h", "r")
        errors = list(Path(self.tmp.name).glob("*.errors"))
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].read_bytes(), b".\n")

    def test_the_default_folder_is_written_only_for_a_real_session(self):
        with golden.tempdir() as home, mock.patch.dict(os.environ, {"HOOK_BLOCK_LOG_DIR": ""}):
            os.environ.pop("HOOK_BLOCK_LOG_DIR")
            with mock.patch.object(Path, "home", return_value=Path(home)):
                events.note_payload({"session_id": "s1"})  # a test payload: no transcript
                events.record("h", "r")
                self.assertFalse((Path(home) / ".claude").exists())
                transcript = Path(home) / "t.jsonl"
                transcript.write_text("{}")
                events.note_payload({"session_id": "s1", "transcript_path": str(transcript)})
                events.record("h", "r")
                files = list((Path(home) / ".claude" / "state" / "hook-blocks").glob("*.jsonl"))
                self.assertEqual(len(files), 1)


    # -- logging can never wait, follow a link, or lose a line without counting it ----------------
    def month(self) -> str:
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")

    def errors(self) -> bytes:
        path = Path(self.tmp.name) / (self.month() + ".errors")
        return path.read_bytes() if path.exists() else b""

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs POSIX named pipes")
    def test_a_fifo_at_the_log_path_does_not_hang_and_is_counted(self):
        os.mkfifo(str(Path(self.tmp.name) / (self.month() + ".jsonl")))
        code = ("import sys; sys.path.insert(0, %r); import hook_block_events as e; "
                "e.record('h', 'r'); print('returned')" % str(Path(__file__).resolve().parent))
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10,
                              env=dict(os.environ, HOOK_BLOCK_LOG_DIR=self.tmp.name))
        self.assertEqual(done.stdout.strip(), "returned")
        self.assertEqual(self.errors(), b".\n")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs POSIX named pipes")
    def test_a_fifo_with_a_reader_is_not_written_to(self):
        fifo = Path(self.tmp.name) / (self.month() + ".jsonl")
        os.mkfifo(str(fifo))
        reader = os.open(str(fifo), os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        events.record("h", "r")
        try:  # empty is BlockingIOError on Linux and b"" on macOS; any bytes mean a write happened
            got = os.read(reader, 10)
        except BlockingIOError:
            got = b""
        self.assertEqual(got, b"", "record() wrote into the pipe")
        self.assertEqual(self.errors(), b".\n")

    def test_a_symbolic_link_at_the_log_path_is_not_followed(self):
        target = Path(self.tmp.name) / "elsewhere"
        target.write_text("keep\n")
        link = Path(self.tmp.name) / (self.month() + ".jsonl")
        try:
            os.symlink(str(target), str(link))
        except (OSError, NotImplementedError):
            self.skipTest("cannot make a symbolic link here")
        self.assertIsNone(events.record("h", "r"))
        self.assertEqual(target.read_text(), "keep\n")
        self.assertEqual(self.errors(), b".\n")

    def test_a_short_write_is_counted_not_lost_silently(self):
        real = os.write
        calls = []

        def short_first(fd, data):
            calls.append(1)
            return real(fd, data[:1]) if len(calls) == 1 else real(fd, data)

        with mock.patch("os.write", side_effect=short_first):
            events.record("h", "r")
        self.assertEqual(self.errors(), b".\n")

    def test_a_directory_at_the_log_path_is_counted(self):
        (Path(self.tmp.name) / (self.month() + ".jsonl")).mkdir()
        self.assertIsNone(events.record("h", "r"))
        self.assertEqual(self.errors(), b".\n")


# Every gate that writes block events, run as its own process. ONE rule for all of them, owned
# here rather than copied into each gate's tests: two review rounds (a97c929c, 6f72ff10) each
# found a gate whose refusal changed when stderr broke, first the release gate (exit 120) and
# then the database gate (one refusal counted twice), because each gate had its own copy.
REPO = Path(__file__).resolve().parents[2]
GATES = {
    "pr-release-gate": [str(REPO / "skills" / "pr-release-gate" / "scripts" / "pr_release_gate.py"), "hook"],
    "supabase-write-gate": [str(REPO / "hooks" / "PreToolUse" / "supabase_write_gate.py")],
}


# An allowed call per gate that WRITES to stderr on its allow path (the release gate says why
# `ready --undo` is allowed), so a broken stderr is met on the way to an allow decision.
ALLOWED = {
    "pr-release-gate": {"tool_name": "Bash", "tool_input": {"command": "gh pr ready 5 --undo"}},
    "supabase-write-gate": {"tool_name": "Bash", "tool_input": {"command": "ls"}},
}


class EveryGateWithABrokenStderr(unittest.TestCase):
    """What a gate decides must not depend on whether its output can be written: a refusal stays
    exit 2 with one event, an allowed call stays exit 0 with none."""

    def run_gate(self, argv: list[str], log_dir: str, payload: bytes = b"not json") -> int:
        read_end, write_end = os.pipe()
        os.close(read_end)  # nobody reads: every write to the gate's stderr fails
        try:
            return subprocess.run([sys.executable, *argv], input=payload,
                                  stdout=subprocess.DEVNULL, stderr=write_end,
                                  env=dict(os.environ, HOOK_BLOCK_LOG_DIR=log_dir),
                                  timeout=120).returncode
        finally:
            os.close(write_end)

    def test_a_refusal_exits_2_and_is_recorded_exactly_once(self):
        for hook_id, argv in GATES.items():
            with self.subTest(gate=hook_id), golden.tempdir() as log_dir:
                self.assertEqual(self.run_gate(argv, log_dir), 2)
                lines = [json.loads(line) for f in sorted(Path(log_dir).glob("*.jsonl"))
                         for line in f.read_text(encoding="utf-8").splitlines() if line]
                self.assertEqual([(e["hook"], e["reason"]) for e in lines],
                                 [(hook_id, "malformed-payload")])

    def test_an_allowed_call_stays_allowed_and_records_nothing(self):
        """Review of c1ca0600 (P1): with stderr broken, `gh pr ready --undo` (allowed, it puts a
        PR back to draft) exited 2 and logged gate-crashed, because its allow message raised."""
        self.assertEqual(set(ALLOWED), set(GATES), "every gate needs an allowed-call case")
        for hook_id, argv in GATES.items():
            with self.subTest(gate=hook_id), golden.tempdir() as log_dir:
                payload = json.dumps(ALLOWED[hook_id]).encode()
                self.assertEqual(self.run_gate(argv, log_dir, payload), 0)
                self.assertEqual(list(Path(log_dir).glob("*.jsonl")), [])


if __name__ == "__main__":
    unittest.main()
