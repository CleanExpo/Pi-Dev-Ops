import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "repeat_rate.py"
HEAD = ("| date | kind | failure | root cause | fix | proof it fails on old behaviour | manual rewritten "
        "| old cache removed | global | status |\n|---|---|---|---|---|---|---|---|---|---|\n")


def run(text):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ledger.md"
        p.write_text(HEAD + text)
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(p)], capture_output=True, text=True)
        return r.returncode, r.stdout


def row(date, kind, status, mid="x | x | x | x | x | x | x"):
    return f"| {date} | {kind} | {mid} | {status} |\n"


class RepeatRate(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(run(row("2026-11-02", "a", "closed") + row("2026-11-03", "b", "open"))[0], 0)

    def test_repeat_before_close_is_reported_not_failed(self):
        code, out = run(row("2026-11-02", "a", "open") + row("2026-11-09", "a", "open"))
        self.assertEqual(code, 0)
        self.assertIn("REPEATED kind=a", out)

    def test_planted_recurrence_after_closed_fails(self):
        code, out = run(row("2026-11-02", "a", "closed") + row("2026-11-10", "a", "open"))
        self.assertEqual(code, 1)
        self.assertIn("RECURRED after closed", out)

    def test_closed_row_with_blank_column_fails(self):
        self.assertEqual(run(row("2026-11-02", "a", "closed", "x | x | | x | x | x | x"))[0], 1)

    def test_bad_date_and_empty_are_unknown(self):
        self.assertEqual(run(row("soon", "a", "open"))[0], 2)
        self.assertEqual(run("")[0], 2)

    def test_trend_flag(self):
        t = (row("2026-11-02", "a", "open") + row("2026-11-03", "a", "open")
             + row("2026-11-10", "a", "open") + row("2026-11-11", "a", "open"))
        self.assertIn("TREND NOT FALLING", run(t)[1])


if __name__ == "__main__":
    unittest.main()
