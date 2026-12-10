#!/usr/bin/env python3
"""Suite for the Gatehouse pack. Runs as `python3 skills/gatehouse/tests/test_gatehouse.py`.

Every test works in a temp folder. Each control is paired with the bad input it must refuse.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
GH = SCRIPTS / "gatehouse.py"


def run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, cwd=cwd, timeout=120)


class RunState(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gatehouse-test-")
        self.dir = Path(self.tmp.name) / "run"
        r = self.gh("init", "--run-id", "T1", "--ticket", "TEST-1", "--goal", "test goal")
        self.assertEqual(r.returncode, 0, r.stderr)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def gh(self, *args: str) -> subprocess.CompletedProcess:
        return run(str(GH), "--dir", str(self.dir), *args)

    def state(self) -> dict:
        return json.loads((self.dir / "state.json").read_text())

    def test_init_creates_folder_and_templates(self) -> None:
        for name in ("state.json", "ledger.md", "heartbeat.txt", "STATUS.html", "RUN-CONTRACT.md",
                     "DECISIONS.md", "BUILD-BATON.md", "KNOWLEDGE.md", "MORNING-REPORT.md"):
            self.assertTrue((self.dir / name).exists(), name)
        self.assertEqual(list(self.state()["units"]), [f"U{i}" for i in range(8)])

    def test_init_refuses_reset_and_keeps_edited_template(self) -> None:
        (self.dir / "DECISIONS.md").write_text("mine\n")
        r = self.gh("init", "--run-id", "T2", "--ticket", "X", "--goal", "y")
        self.assertEqual(r.returncode, 2)
        self.assertIn("refusing to reset", r.stderr)
        self.assertEqual(self.state()["run_id"], "T1")
        self.assertEqual((self.dir / "DECISIONS.md").read_text(), "mine\n")

    def test_init_needs_goal_and_unique_units(self) -> None:
        other = Path(self.tmp.name) / "other"
        r = run(str(GH), "--dir", str(other), "init", "--run-id", "A", "--ticket", "B")
        self.assertEqual(r.returncode, 2)
        r = run(str(GH), "--dir", str(other), "init", "--run-id", "A", "--ticket", "B", "--goal", "g",
                "--unit", "X", "one", "--unit", "X", "two")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((other / "state.json").exists())
        r = run(str(GH), "--dir", str(other), "init", "--run-id", "A", "--ticket", "B", "--goal", "g",
                "--unit", "B1", "build")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(json.loads((other / "state.json").read_text())["units"]), ["B1"])

    def test_ledger_ignores_duplicate_and_escapes_pipes(self) -> None:
        self.assertEqual(self.gh("ledger", "U1", "a | b\nc", "e.log").returncode, 0)
        self.assertEqual(self.gh("ledger", "U1", "again", "e.log").returncode, 0)
        rows = [ln for ln in (self.dir / "ledger.md").read_text().splitlines() if ln.startswith("| U1 |")]
        self.assertEqual(len(rows), 1)
        self.assertIn("a \\| b c", rows[0])

    def test_ledger_row_keeps_four_columns_for_any_text(self) -> None:
        # Review round 1 (84383b51): a backslash before a pipe cancelled the pipe's escape.
        def delimiters(row: str) -> int:
            count, i = 0, 0
            while i < len(row):
                if row[i] == "\\":
                    i += 2
                    continue
                count += row[i] == "|"
                i += 1
            return count

        for n, text in enumerate(["alpha\\|beta", "a\\\\|b", "end\\", "\\", "x|y\\|z\\\\"]):
            uid = f"L{n}"
            self.assertEqual(self.gh("ledger", uid, text, text).returncode, 0)
            row = next(ln for ln in (self.dir / "ledger.md").read_text().splitlines() if ln.startswith(f"| {uid} |"))
            self.assertEqual(delimiters(row), 5, f"{text!r} -> {row!r}")

    def test_heartbeat_stays_one_line(self) -> None:
        self.assertEqual(self.gh("phase", "build\nstatus=FINISHED").returncode, 0)
        self.assertEqual(len((self.dir / "heartbeat.txt").read_text().splitlines()), 1)
        self.assertEqual(self.gh("phase", " \n ").returncode, 2)

    def test_badges_must_climb_in_order(self) -> None:
        r = self.gh("unit", "U4", "tested=yes")
        self.assertEqual(r.returncode, 2)
        self.assertIn("tested is set but local is not", r.stderr)
        self.assertFalse(self.state()["units"]["U4"]["badges"]["tested"])
        self.assertEqual(self.gh("unit", "U4", "local=yes", "tested=yes").returncode, 0)
        self.assertTrue(self.state()["units"]["U4"]["badges"]["tested"])

    def test_green_needs_proof(self) -> None:
        self.assertEqual(self.gh("unit", "U4", "status=green").returncode, 2)
        self.assertEqual(self.gh("unit", "U4", "status=green", "proof=evidence/a.log").returncode, 0)

    def test_unknown_unit_field_and_status_refused(self) -> None:
        self.assertEqual(self.gh("unit", "U99", "status=yellow").returncode, 2)
        self.assertEqual(self.gh("unit", "U1", "colour=red").returncode, 2)
        self.assertEqual(self.gh("unit", "U1", "status=purple").returncode, 2)
        self.assertEqual(self.gh("phase", "build", "--status", "DONE").returncode, 2)
        self.assertEqual(self.state()["phase"], "preflight")

    def test_attempt_budget_stalls_at_three(self) -> None:
        for _ in range(3):
            self.assertEqual(self.gh("attempt", "U4").returncode, 0)
        r = self.gh("attempt", "U4")
        self.assertEqual(r.returncode, 3)
        unit = self.state()["units"]["U4"]
        self.assertEqual((unit["attempts"], unit["status"]), (3, "red"))

    def test_contradictory_state_refused_on_load(self) -> None:
        state = self.state()
        state["units"]["U1"]["badges"]["live_verified"] = True
        (self.dir / "state.json").write_text(json.dumps(state))
        r = self.gh("beat")
        self.assertEqual(r.returncode, 2)
        self.assertIn("state_unreadable", r.stderr)

    def test_budget_and_attempts_cannot_be_edited(self) -> None:
        # Review round 2 (07f6bed9) P2: budget=9 after a stall let attempts continue.
        for pair in ("budget=9", "attempts=0"):
            self.assertEqual(self.gh("unit", "U1", pair).returncode, 2, pair)
        unit = self.state()["units"]["U1"]
        self.assertEqual((unit["attempts"], unit["budget"]), (0, 3))

    def test_wrong_types_refused_on_load(self) -> None:
        def broken(change) -> int:
            state = self.state()
            change(state)
            (self.dir / "state.json").write_text(json.dumps(state))
            r = self.gh("beat")
            (self.dir / "state.json").write_text(json.dumps(good))
            return r.returncode

        good = self.state()
        cases = {
            "badge as text": lambda s: s["units"]["U1"]["badges"].update(local="yes"),
            "extra badge": lambda s: s["units"]["U1"]["badges"].update(shipped=True),
            "attempts as bool": lambda s: s["units"]["U1"].update(attempts=True),
            "budget as float": lambda s: s["units"]["U1"].update(budget=3.0),
            "proof as number": lambda s: s["units"]["U1"].update(proof=7),
            "goal missing": lambda s: s.pop("goal"),
            "worktree as list": lambda s: s.update(worktree=["a"]),
            "unit not object": lambda s: s["units"].update(U1="done"),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.assertEqual(broken(change), 2)
        self.assertEqual(self.gh("beat").returncode, 0)

    def test_status_page_escapes_html(self) -> None:
        self.assertEqual(self.gh("decide", "<script>alert(1)</script> approve?").returncode, 0)
        page = (self.dir / "STATUS.html").read_text()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_gatehouse_dir_env(self) -> None:
        import os
        env = dict(os.environ, GATEHOUSE_DIR=str(self.dir))
        r = subprocess.run([sys.executable, str(GH), "phase", "build"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["phase"], "build")


class HarnessSelfTest(unittest.TestCase):
    """selftest.py must pass its positive cases and its negative control must go red."""

    def test_dup_and_sha_pass(self) -> None:
        for mode in ("dup", "sha"):
            r = run(str(SCRIPTS / "selftest.py"), mode)
            self.assertEqual(r.returncode, 0, mode + r.stdout + r.stderr)

    @unittest.skipIf(sys.platform.startswith("win"), "SIGKILL is POSIX only")
    def test_kill_resumes_and_negative_control_fails(self) -> None:
        r = run(str(SCRIPTS / "selftest.py"), "kill")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run(str(SCRIPTS / "selftest.py"), "kill-noresume")
        self.assertEqual(r.returncode, 1, "negative control passed: the kill test can no longer go red\n" + r.stdout)


class Receipts(unittest.TestCase):
    """verify_evidence.py: one corrupt row makes the whole file untrusted (review round 2, 07f6bed9)."""

    GOOD = "a" * 40

    def verdict(self, rows: list, max_dirty: str = "0", checks: tuple = ("A",)) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))
            return run(str(SCRIPTS / "verify_evidence.py"), str(path), self.GOOD, max_dirty, *checks).returncode

    def test_good_receipt_with_extra_fields_passes(self) -> None:
        ok = {"check": "A", "exit_code": 0, "sha": self.GOOD, "dirty_files": 0, "command": "pytest", "time": "t"}
        self.assertEqual(self.verdict([ok]), 0)

    def test_malformed_rows_fail(self) -> None:
        ok = {"check": "A", "exit_code": 0, "sha": self.GOOD, "dirty_files": 0}
        cases = {
            "scalar row after good": [ok, '"malformed row"'],
            "array row": [ok, "[1, 2]"],
            "not json": [ok, "{oops"],
            "exit_code false": [dict(ok, exit_code=False)],
            "dirty_files false": [dict(ok, dirty_files=False)],
            "dirty_files negative": [dict(ok, dirty_files=-1)],
            "exit_code text": [dict(ok, exit_code="0")],
            "sha upper case": [dict(ok, sha="A" * 40)],
            "missing dirty_files": [{"check": "A", "exit_code": 0, "sha": self.GOOD}],
            "empty check": [dict(ok, check="")],
            "corrupt row for another check": [ok, {"check": "B", "exit_code": True, "sha": self.GOOD,
                                                   "dirty_files": 0}],
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertEqual(self.verdict(rows), 1)

    def test_bad_usage_is_exit_2(self) -> None:
        ok = {"check": "A", "exit_code": 0, "sha": self.GOOD, "dirty_files": 0}
        self.assertEqual(self.verdict([ok], max_dirty="-1"), 2)
        self.assertEqual(self.verdict([ok], max_dirty="x"), 2)


class ReviewAudit(unittest.TestCase):
    """Ported from the MacBook Codex fixture of 16/11/2026 (ten cases)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="gatehouse-audit-")
        root = Path(cls.tmp.name)
        cls.repo = repo = root / "repo"
        repo.mkdir()

        def git(*args: str) -> str:
            return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                                  text=True).stdout.strip()

        git("init", "-q", "-b", "main")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "user.name", "Local fixture")
        git("config", "commit.gpgsign", "false")
        (repo / "app.py").write_text("value = 1\n")
        git("add", "app.py")
        git("commit", "-q", "-m", "base")
        cls.base = git("rev-parse", "HEAD")
        git("switch", "-q", "-c", "candidate")
        (repo / "app.py").write_text("value = 2\n")
        git("add", "app.py")
        git("commit", "-q", "-m", "candidate")
        head = git("rev-parse", "HEAD")
        cls.report = {"schema": 2, "base_sha": cls.base, "head_sha": head, "verdict": "PASS",
                      "blocking_findings": [], "reviewer_agent": "reviewer", "implementation_agent": "builder",
                      "reviewer_session_id": "fixture-only",
                      "coverage": {"reviewed": ["app.py"], "not_reviewed": []}}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def audit(self, report: object) -> int:
        path = Path(self.tmp.name) / "report.json"
        path.write_text(json.dumps(report))
        r = run(str(SCRIPTS / "review_evidence_audit.py"), "--repo", str(self.repo), "--report", str(path),
                "--base", self.base)
        json.loads(r.stdout)
        return r.returncode

    def variant(self, **changes) -> dict:
        r = copy.deepcopy(self.report)
        r.update(changes)
        return r

    def test_complete_report_passes(self) -> None:
        self.assertEqual(self.audit(self.report), 0)

    def test_gaps_hold(self) -> None:
        cases = {
            "omitted file": self.variant(coverage={"reviewed": [], "not_reviewed": []}),
            "declared unread": self.variant(coverage={"reviewed": [], "not_reviewed": [
                {"path": "app.py", "reason": "not read"}]}),
            "stale head": self.variant(head_sha=self.base),
            "foreign file": self.variant(coverage={"reviewed": ["app.py", "other.py"], "not_reviewed": []}),
            "self review": self.variant(reviewer_agent="builder"),
            "contradictory": self.variant(coverage={"reviewed": ["app.py"], "not_reviewed": [
                {"path": "app.py", "reason": "both"}]}),
            "duplicate": self.variant(coverage={"reviewed": ["app.py", "app.py"], "not_reviewed": []}),
            "malformed": [],
            "schema as float": self.variant(schema=2.0),
        }
        for name, report in cases.items():
            with self.subTest(name):
                self.assertEqual(self.audit(report), 2)

    def test_dirty_tree_holds(self) -> None:
        target = self.repo / "app.py"
        original = target.read_text()
        try:
            target.write_text("value = 3\n")
            self.assertEqual(self.audit(self.report), 2)
        finally:
            target.write_text(original)


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
