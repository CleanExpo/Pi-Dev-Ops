#!/usr/bin/env python3
"""slop-sweep fails on planted slop and passes clean copy.

Every check here runs the real script as a subprocess and asserts its exit code first,
then the named hit. Each failing case plants exactly one fault in otherwise clean text, so
a pass on the clean twin proves the fault, not the surroundings, is what fired.
Plain unittest; exits 1 on any failure.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "slop_sweep.py"
FIXTURES = HERE / "fixtures"
CLEAN_LINE = "Send the file and we will reply within one business day."


def sweep(*args):
    result = subprocess.run([sys.executable, str(SCRIPT), *args],
                            capture_output=True, text=True, timeout=60)
    return result.returncode, result.stdout + result.stderr


class SlopSweep(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="slop-sweep-"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_clean_copy_passes(self):
        code, out = sweep(self.write("clean.md", CLEAN_LINE + "\n"))
        self.assertEqual(code, 0, out)
        self.assertIn("1 file(s) clean", out)

    def test_planted_banned_phrase_fails_and_is_named(self):
        code, out = sweep(self.write("slop.md", "Leverage AI to start your growth journey.\n"))
        self.assertEqual(code, 1, out)
        self.assertIn("slop.md:1", out)
        self.assertIn('banned phrase "leverage"', out)
        self.assertIn('banned phrase "journey"', out)

    def test_each_doctrine_pattern_fires(self):
        cases = [
            ("This is not just a chat, but a partner.", "not just ... but"),
            ("In today's fast-paced world, owners need help.", "in today's fast-paced world"),
            ("It's important to note that prices change.", "it's important to note"),
            ("A holistic plan.", "holistic"),
            ("Unleash your team.", "unleash"),
            ("A transformative result.", "transformative"),
            ("Real synergy.", "synergy"),
        ]
        for text, label in cases:
            with self.subTest(label=label):
                code, out = sweep(self.write("copy.md", text + "\n"))
                self.assertEqual(code, 1, out)
                self.assertIn(f'"{label}"', out)

    def test_emoji_fails(self):
        code, out = sweep(self.write("emoji.tsx", "const done = 'Sent \U0001F680'\n"))
        self.assertEqual(code, 1, out)
        self.assertIn("emoji", out)

    def test_excluded_brand_fails_only_when_named(self):
        path = self.write("brand.md", "Also try Acme Widgets for this.\n")
        code, out = sweep(path)
        self.assertEqual(code, 0, out)
        code, out = sweep("--exclude-brand", "Acme Widgets", path)
        self.assertEqual(code, 1, out)
        self.assertIn('brand name "Acme Widgets"', out)

    def test_config_file_adds_brands_and_phrases(self):
        config = self.write("slop.json", json.dumps({"brands": ["Acme"], "phrases": ["game changer"]}))
        path = self.write("copy.md", "Acme is a game changer.\n")
        code, out = sweep("--config", config, path)
        self.assertEqual(code, 1, out)
        self.assertIn('brand name "Acme"', out)
        self.assertIn('banned phrase "game changer"', out)

    def test_unsourced_figure_fails_in_prose_and_passes_with_a_source(self):
        code, out = sweep(self.write("claim.md", "Clients see 47% more leads in a month.\n"))
        self.assertEqual(code, 1, out)
        self.assertIn('unsourced figure', out)
        code, out = sweep(self.write("sourced.md", "Clients see 47% more leads (source: https://example.com/study).\n"))
        self.assertEqual(code, 0, out)

    def test_figures_in_code_are_not_flagged(self):
        code, out = sweep(self.write("style.tsx", "const w = { width: '50%' }\n"))
        self.assertEqual(code, 0, out)

    def test_empty_scan_is_not_a_pass(self):
        empty = self.dir / "empty"
        empty.mkdir()
        code, out = sweep(str(empty))
        self.assertEqual(code, 1, out)
        self.assertIn("no files found", out)

    def test_bad_config_is_refused(self):
        clean = self.write("clean.md", CLEAN_LINE + "\n")
        for name, text in (("bad.json", "{not json"), ("int.json", '{"brands": 4}'),
                           ("list.json", "[]"), ("mixed.json", '{"phrases": ["ok", 3]}')):
            with self.subTest(config=name):
                code, out = sweep("--config", self.write(name, text), clean)
                self.assertEqual(code, 2, out)
                self.assertNotIn("Traceback", out)

    def test_missing_named_path_fails_even_beside_a_clean_file(self):
        clean = self.write("clean.md", CLEAN_LINE + "\n")
        code, out = sweep(str(self.dir / "missing.md"), clean)
        self.assertEqual(code, 1, out)
        self.assertIn("does not exist", out)

    def test_committed_fixtures(self):
        code, out = sweep(str(FIXTURES / "clean.md"))
        self.assertEqual(code, 0, out)
        code, out = sweep(str(FIXTURES / "planted.md"))
        self.assertEqual(code, 1, out)


if __name__ == "__main__":
    unittest.main()
