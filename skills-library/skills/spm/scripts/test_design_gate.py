#!/usr/bin/env python3
"""Guards for the design gate. The two red cases are the two CCW client console drafts of
12/11/2026, rebuilt as briefs: draft 1 (generic canvas look, grey placeholders, never rendered)
and draft 2 (house tokens cited, real photos, but a dark ground and never rendered).
Run: python3 skills/spm/scripts/test_design_gate.py
"""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("design_gate", HERE / "design_gate.py")
dg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dg)

TOKENS = ":root {\n  --pub-bg: #0d1020;\n  --pub-accent: #ec7b41;\n}\n"
SHELL = "export function PortalShell() {\n  return null\n}\n"


class Fixture:
    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "tokens.css").write_text(TOKENS)
        (self.root / "portal-shell.tsx").write_text(SHELL)
        for f in ("air-mover.webp", "hero.jpg", "desktop.png", "phone.png"):
            (self.root / f).write_bytes(b"x")

    def brief(self, body):
        p = self.root / "design-brief.md"
        p.write_text(body)
        return p


GREEN = """# Brief
## Tokens
- `tokens.css:3` copper accent
## Shell
- `portal-shell.tsx:1`
## Images
- air-mover.webp
- hero.jpg
## Ground
ground: #F6F5F1
## Renders
desktop: desktop.png
phone: phone.png
## Critic
verdict: PASS
score: 90
"""

# Draft 1, 12/11/2026: no house citations, grey placeholder boxes, never rendered or critiqued.
DRAFT_1 = """# Brief
## Tokens
Inter, cream ground, blue accent (own look)
## Shell
none
## Images
- placeholder: CCW photo
## Ground
ground: #F6F5F1
"""

# Draft 2, 12/11/2026: house tokens and real photos, but the whole page dark and never rendered.
DRAFT_2 = """# Brief
## Tokens
- `tokens.css:2`
## Shell
- `portal-shell.tsx:1`
## Images
- air-mover.webp
## Ground
ground: #0d1020
"""


class DesignGateTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()

    def tearDown(self):
        self.fx.dir.cleanup()

    def test_green_brief_passes(self):
        self.assertEqual(dg.check(self.fx.brief(GREEN)), [])

    def test_draft_1_generic_look_is_refused(self):
        errs = " ".join(dg.check(self.fx.brief(DRAFT_1)))
        for want in ("tokens: no path:line", "shell: no path:line", "placeholder", "no desktop render",
                     "no phone render", "critic"):
            self.assertIn(want, errs)

    def test_draft_2_dark_unrendered_is_refused(self):
        errs = " ".join(dg.check(self.fx.brief(DRAFT_2)))
        self.assertIn("is dark", errs)
        self.assertIn("no desktop render", errs)
        self.assertNotIn("tokens:", errs)  # its citations were real: only the real gaps are named

    def test_dark_ground_allowed_only_with_recorded_founder_decision(self):
        body = GREEN.replace("ground: #F6F5F1", "ground: #0d1020\ndark-approved: Phill 12/11/2026")
        self.assertEqual(dg.check(self.fx.brief(body)), [])

    def test_citation_to_missing_file_or_line_is_refused(self):
        self.assertTrue(dg.check(self.fx.brief(GREEN.replace("tokens.css:3", "nope.css:3"))))
        self.assertTrue(dg.check(self.fx.brief(GREEN.replace("tokens.css:3", "tokens.css:99"))))

    def test_missing_render_file_is_refused(self):
        self.assertTrue(dg.check(self.fx.brief(GREEN.replace("phone.png", "gone.png"))))

    def test_critic_below_bar_is_refused(self):
        self.assertTrue(dg.check(self.fx.brief(GREEN.replace("score: 90", "score: 70"))))
        self.assertTrue(dg.check(self.fx.brief(GREEN.replace("verdict: PASS", "verdict: FAIL"))))

    def test_cli_exit_codes(self):
        ok = subprocess.run([sys.executable, str(HERE / "design_gate.py"), str(self.fx.brief(GREEN))],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        bad = subprocess.run([sys.executable, str(HERE / "design_gate.py"), str(self.fx.brief(DRAFT_2))],
                             capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("REFUSED", bad.stderr)

    def test_placeholder_image_is_named_as_placeholder(self):
        (self.fx.root / "placeholder-ccw.jpg").write_bytes(b"x")  # exists, so only the word rule can catch it
        errs = dg.check(self.fx.brief(GREEN.replace("- hero.jpg", "- placeholder-ccw.jpg")))
        self.assertIn("images: placeholder or stock entry: placeholder-ccw.jpg", errs)

    def test_prose_ratios_are_not_citations(self):
        # The CCW console brief of 12/11/2026 wrote "muted text (5.4:1)"; the gate read 5.4 as a file.
        body = GREEN.replace("- `tokens.css:3` copper accent", "- `tokens.css:3` muted text (5.4:1), copper 2.5:1")
        self.assertEqual(dg.check(self.fx.brief(body)), [])

    def test_bare_citation_without_backticks_is_refused(self):
        errs = " ".join(dg.check(self.fx.brief(GREEN.replace("`tokens.css:3`", "tokens.css:3"))))
        self.assertIn("tokens: no path:line", errs)

    def test_dark_approval_needs_a_date(self):
        body = GREEN.replace("ground: #F6F5F1", "ground: #0d1020\ndark-approved: no")
        self.assertIn("is dark", " ".join(dg.check(self.fx.brief(body))))

    def test_non_ascii_score_is_refused_not_crashed(self):
        self.assertTrue(dg.check(self.fx.brief(GREEN.replace("score: 90", "score: ⁸⁵"))))

    def test_luminance_anchors(self):
        self.assertGreater(dg.luminance("#F6F5F1"), dg.MIN_GROUND_LUMINANCE)
        self.assertLess(dg.luminance("#0d1020"), 0.05)


if __name__ == "__main__":
    unittest.main(verbosity=1)
