"""Guard tests for run_mutants.py: a mutant that never ran its named test is not caught.

ORCH_MUTANTS_UNDER_TEST, when set, names the run_mutants.py to load (used to watch these
tests fail against an older copy).
"""
import contextlib
import importlib.util
import io
import os
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.environ.get("ORCH_MUTANTS_UNDER_TEST") or os.path.join(HERE, "run_mutants.py")


def load():
    spec = importlib.util.spec_from_file_location("run_mutants_under_test", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # An older copy may sit elsewhere; its paths must still name this skill's sources.
    mod.HERE = HERE
    mod.SCRIPT = os.path.join(HERE, "..", "scripts", "orchestrator.py")
    if hasattr(mod, "INSTALLER"):
        mod.INSTALLER = os.path.join(HERE, "..", "install", "install_orchestrator.py")
        mod.TARGETS = {
            "orchestrator": (mod.SCRIPT, "test_orchestrator", "ORCH_UNDER_TEST"),
            "installer": (mod.INSTALLER, "test_install", "ORCH_INSTALLER_UNDER_TEST"),
        }
    return mod


R = load()


def run_with(mutants):
    out = io.StringIO()
    with mock.patch.object(R, "MUTANTS", mutants), contextlib.redirect_stdout(out):
        rc = R.main()
    return rc, out.getvalue()


class TestMutantRunner(unittest.TestCase):
    def test_mutant_that_cannot_compile_is_not_caught(self):
        rc, out = run_with([("broken-syntax", '"pc", "exit 0")', '"pc", "exit 0"))))',
                             "test_pc_probe_command_runs_on_windows_and_posix")])
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("broken-syntax                      CAUGHT", out)

    def test_mutant_that_fails_on_import_is_not_caught(self):
        # Compiles, but the module dies on import, so the named test never runs.
        rc, out = run_with([("import-error", "PROBES = (", "PROBES = undefined_name + (",
                             "test_pc_probe_command_runs_on_windows_and_posix")])
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("import-error                       CAUGHT", out)

    def test_real_mutant_is_still_caught(self):
        # Positive control: the judge must not simply reject everything.
        rc, out = run_with([("pc-probe-posix-only", '"pc", "exit 0")', '"pc", "true")',
                             "test_pc_probe_command_runs_on_windows_and_posix")])
        self.assertEqual(rc, 0, out)
        self.assertIn("CAUGHT", out)


if __name__ == "__main__":
    unittest.main()
