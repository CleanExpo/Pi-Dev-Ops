#!/usr/bin/env python3
"""needs_you.py: only in_review tasks (and tasks waiting on Phill) are listed, one line each with a
link and one recommendation; anything it cannot read or trust stops the run with a non-zero exit
and nothing printed as a list, so an unreadable folder never reads as "nothing needs you".

Run: python3 skills/spm/scripts/test_needs_you.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "needs_you.py"


def task(n, status="todo", **extra):
    t = {"id": f"TASK-{n}", "title": f"Task {n}", "status": status, "owner_session": "local_x",
         "links": {"linear": f"UNI-{n}"}}
    if status == "in_review":
        t.update(ask=f"Decide task {n}?", recommendation=f"Yes for {n}")
    t.update(extra)
    return t


class NeedsYou(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "2026-12-12-demo"
        (self.root / "tasks").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, t, folder=None, raw=None):
        d = self.root / "tasks" / (folder or t["id"])
        d.mkdir(parents=True, exist_ok=True)
        (d / "task.json").write_text(raw if raw is not None else json.dumps(t))

    def run_it(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *(args or [str(self.root)])],
                              capture_output=True, text=True, timeout=60)

    def assertRefused(self, p, word):
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(p.stdout, "", "a refused run must print no list")
        self.assertIn(word, p.stderr)

    # --- what it lists -------------------------------------------------------------
    def test_lists_only_in_review_and_waiting_on_phill(self):
        self.put(task(1, "in_review"))
        self.put(task(2, "in_progress"))
        self.put(task(3, "in_progress", waiting_on="Phill", ask="Approve the spend?",
                      recommendation="No, wait for the quote"))
        self.put(task(4, "done"))
        self.put(task(5, "canceled"))
        self.put(task(6, "todo"))
        p = self.run_it()
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.strip().splitlines()
        listed = [l for l in lines if l.startswith("TASK-")]
        self.assertEqual([l.split()[0] for l in listed], ["TASK-1", "TASK-3"], p.stdout)
        self.assertIn("UNI-1", listed[0])
        self.assertIn("Yes for 1", listed[0])
        self.assertIn("No, wait for the quote", listed[1])

    def test_waiting_on_someone_else_is_not_an_ask_for_phill(self):
        self.put(task(1, "in_progress", waiting_on="Toby"))
        p = self.run_it()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("TASK-1", p.stdout)

    def test_an_empty_result_says_how_many_tasks_were_read(self):
        self.put(task(1, "done"))
        self.put(task(2, "todo"))
        p = self.run_it()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("2 tasks read", p.stdout)

    def test_tasks_sort_by_number_not_text(self):
        self.put(task(10, "in_review"))
        self.put(task(2, "in_review"))
        p = self.run_it()
        listed = [l.split()[0] for l in p.stdout.splitlines() if l.startswith("TASK-")]
        self.assertEqual(listed, ["TASK-2", "TASK-10"])

    # --- what it refuses -----------------------------------------------------------
    def test_unknown_status_is_refused(self):
        self.put(task(1, "blocked"))
        self.assertRefused(self.run_it(), "status")

    def test_missing_id_is_refused(self):
        t = task(1)
        del t["id"]
        self.put(t, folder="TASK-1")
        self.assertRefused(self.run_it(), "id")

    def test_missing_title_is_refused(self):
        t = task(1)
        t["title"] = "  "
        self.put(t)
        self.assertRefused(self.run_it(), "title")

    def test_duplicate_id_is_refused(self):
        self.put(task(1))
        self.put(task(1), folder="TASK-2", raw=json.dumps(task(1)))
        self.assertRefused(self.run_it(), "duplicate")

    def test_folder_name_must_match_id(self):
        self.put(task(1), folder="TASK-7")
        self.assertRefused(self.run_it(), "folder")

    def test_corrupt_json_is_refused(self):
        self.put(task(1), raw='{"id": "TASK-1", "title":')
        self.assertRefused(self.run_it(), "TASK-1")

    def test_non_object_json_is_refused(self):
        self.put(task(1), raw="[1, 2]")
        self.assertRefused(self.run_it(), "object")

    def test_task_folder_without_task_json_is_refused(self):
        (self.root / "tasks" / "TASK-1").mkdir()
        self.assertRefused(self.run_it(), "task.json")

    def test_missing_folder_or_tasks_dir_is_refused(self):
        self.assertRefused(self.run_it(str(self.root / "nope")), "not found")
        (self.root / "tasks").rmdir()
        self.assertRefused(self.run_it(), "tasks")

    def test_an_ask_without_one_recommendation_is_refused(self):
        t = task(1, "in_review")
        del t["recommendation"]
        self.put(t)
        self.assertRefused(self.run_it(), "recommendation")

    def test_an_ask_without_a_link_is_refused(self):
        self.put(task(1, "in_review", links={}))
        self.assertRefused(self.run_it(), "link")

    # --- one task, one line (UNI-3933) --------------------------------------------------
    # Every character str.splitlines() breaks on, so no field can split one task over two lines.
    BREAKS = ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", " ", " "]

    def test_a_line_break_in_any_printed_field_is_refused(self):
        for field in ("title", "ask", "recommendation"):
            for br in self.BREAKS:
                with self.subTest(field=field, br=repr(br)):
                    for f in (self.root / "tasks").iterdir():
                        (f / "task.json").unlink()
                        f.rmdir()
                    t = task(1, "in_review")
                    t[field] = f"first{br}second"
                    self.put(t)
                    p = self.run_it()
                    self.assertRefused(p, "line break")
                    self.assertIn(field, p.stderr)

    def test_a_line_break_in_a_link_value_or_key_is_refused(self):
        self.put(task(1, "in_review", links={"pr": "https://x/1\nTASK-9  fake line"}))
        self.assertRefused(self.run_it(), "line break")
        self.put(task(1, "in_review", links={"pr\nx": "https://x/1"}))
        self.assertRefused(self.run_it(), "line break")

    def test_a_line_break_in_a_task_that_is_not_listed_is_still_refused(self):
        # The file is wrong whatever its status; refusing only listed tasks would hide it until it is.
        self.put(task(1, "todo", title="one\ntwo"))
        self.assertRefused(self.run_it(), "line break")

    def test_a_line_break_in_a_field_that_is_never_printed_is_refused(self):
        self.put(task(1, "todo", owner_session="local_x\nsecond"))
        self.assertRefused(self.run_it(), "owner_session")

    def test_a_line_break_anywhere_in_the_file_is_refused_however_deep(self):
        # One rule for the whole file: a key or text at any depth, in objects or lists.
        for extra in ({"metadata": {"note": "One\nTASK-9 fake"}},
                      {"metadata": {"One\nTASK-9 fake": "value"}},
                      {"metadata": ["ok", ["One\nTASK-9 fake"]]},
                      {"links": {"pr": "https://x/1", "more": {"deep": "a b"}}}):
            with self.subTest(extra=extra):
                for f in (self.root / "tasks").iterdir():
                    (f / "task.json").unlink()
                    f.rmdir()
                self.put(task(1, "in_review", **extra))
                self.assertRefused(self.run_it(), "line break")

    def test_a_line_break_in_the_folder_path_is_refused(self):
        # The summary line prints the folder; a crafted folder name must not forge a task line.
        bad = Path(self._tmp.name) / "demo\nTASK-9  forged"
        (bad / "tasks").mkdir(parents=True)
        self.root = bad
        self.put(task(1, "in_review"))
        p = self.run_it()
        self.assertRefused(p, "line break")
        self.assertNotIn("TASK-9", p.stdout)

    def test_each_listed_task_prints_exactly_one_line(self):
        self.put(task(1, "in_review", title="Tabs\tand  spaces are fine"))
        self.put(task(2, "in_review"))
        p = self.run_it()
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 3, p.stdout)       # header plus one line per task
        self.assertTrue(lines[1].startswith("TASK-1") and lines[2].startswith("TASK-2"), p.stdout)

    def test_one_bad_file_stops_the_whole_list(self):
        self.put(task(1, "in_review"))
        self.put(task(2, "nonsense"))
        p = self.run_it()
        self.assertRefused(p, "TASK-2")
        self.assertNotIn("TASK-1", p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
