"""Tests for install_orchestrator.py (spec AC-3). launchctl is a stub script that records its calls."""
import importlib.util
import os
import plistlib
import shutil
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.environ.get("ORCH_INSTALLER_UNDER_TEST") or os.path.join(HERE, "..", "install", "install_orchestrator.py")


def load():
    spec = importlib.util.spec_from_file_location("install_orchestrator_under_test", INSTALLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


I = load()
LABELS = ("com.unite.orchestrator", "com.unite.orchestrator-deadman")


class TestInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.agents = os.path.join(t, "LaunchAgents")
        self.state = os.path.join(t, "state")
        self.calls = os.path.join(t, "calls.log")
        self.loaded = os.path.join(t, "loaded")
        os.makedirs(self.loaded)
        self.stub = os.path.join(t, "launchctl")
        with open(self.stub, "w") as f:
            f.write("#!/bin/sh\n"
                    'echo "$@" >> "%s"\n'
                    'L="%s"\n'
                    'case "$1" in\n'
                    '  print) [ -f "$L/$(basename "$2")" ] ;;\n'
                    '  bootstrap) touch "$L/$(basename "$3" .plist)" ;;\n'
                    '  bootout) rm -f "$L/$(basename "$2")" ;;\n'
                    'esac\n' % (self.calls, self.loaded))
        os.chmod(self.stub, 0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def run_inst(self, *extra, host="Phills-Mac-mini.local"):
        with mock.patch.object(I.socket, "gethostname", return_value=host):
            return I.main(list(extra), agents=self.agents, state=self.state, launchctl=self.stub)

    def plists(self):
        out = {}
        for label in LABELS:
            with open(os.path.join(self.agents, label + ".plist"), "rb") as f:
                out[label] = f.read()
        return out

    def test_install_twice_is_identical_and_loaded(self):
        self.assertEqual(self.run_inst(), 0)
        first = self.plists()
        self.assertEqual(self.run_inst(), 0)
        self.assertEqual(self.plists(), first)
        self.assertEqual(sorted(os.listdir(self.loaded)), sorted(LABELS))
        p = plistlib.loads(first["com.unite.orchestrator-deadman"])
        self.assertEqual(p["ProgramArguments"][-1], "--deadman")
        self.assertEqual(p["StartInterval"], 900)
        self.assertEqual(plistlib.loads(first["com.unite.orchestrator"])["StartInterval"], 1800)

    def test_launchd_never_opens_a_log_path(self):
        self.assertEqual(self.run_inst(), 0)
        for label, raw in self.plists().items():
            p = plistlib.loads(raw)
            for key in ("StandardOutPath", "StandardErrorPath"):
                self.assertEqual(p.get(key), "/dev/null", "%s %s" % (label, key))

    def _exe(self, name):
        path = os.path.join(self.tmp.name, "bin", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(path, 0o755)
        return path

    def test_plists_run_a_real_python_not_the_xcode_shim(self):
        # /usr/bin/python3 is one of 78 hard links to the xcode-select shim. TCC sometimes resolves
        # the job to another link (/usr/bin/DeRez, no grant) and refuses the external drive
        # (Mini, 24/11/2026 18:14). The installer must prefer a real interpreter when one exists.
        real = self._exe("python3")
        with mock.patch.object(I, "INTERPRETERS", (real, "/usr/bin/python3")):
            self.assertEqual(self.run_inst(), 0)
        for label, raw in self.plists().items():
            self.assertEqual(plistlib.loads(raw)["ProgramArguments"][0], real, label)

    def test_interpreter_skips_missing_and_non_executable_candidates(self):
        missing = os.path.join(self.tmp.name, "bin", "absent")
        plain = self._exe("plain")
        os.chmod(plain, 0o644)
        last = self._exe("last")
        with mock.patch.object(I, "INTERPRETERS", (missing, plain, last)):
            self.assertEqual(self.run_inst(), 0)
        for label, raw in self.plists().items():
            self.assertEqual(plistlib.loads(raw)["ProgramArguments"][0], last, label)

    def test_launchd_path_finds_user_local_bin_first(self):
        # launchd gives a job the bare system PATH unless the plist sets one. On the Mini the
        # lane CLIs live in ~/.local/bin, so without it every probe exits 127 (binary_missing).
        home = os.path.join(self.tmp.name, "home")
        local_bin = os.path.join(home, ".local", "bin")
        os.makedirs(local_bin)
        stub = os.path.join(local_bin, "claude")
        with open(stub, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(stub, 0o755)
        with mock.patch.object(I, "HOME", home):
            self.assertEqual(self.run_inst(), 0)
        for label, raw in self.plists().items():
            path = plistlib.loads(raw).get("EnvironmentVariables", {}).get("PATH", "")
            dirs = path.split(":")
            self.assertEqual(shutil.which("claude", path=path), stub, label)
            for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
                self.assertIn(d, dirs, label)
            self.assertLess(dirs.index(local_bin), dirs.index("/usr/bin"), label)
            self.assertLess(dirs.index("/usr/local/bin"), dirs.index("/usr/bin"), label)
            self.assertNotIn("~", path, label)
            self.assertNotIn("$", path, label)

    def test_uninstall_removes_plists_and_writes_marker(self):
        self.run_inst()
        self.assertEqual(self.run_inst("--uninstall"), 0)
        for label in LABELS:
            self.assertFalse(os.path.exists(os.path.join(self.agents, label + ".plist")))
        self.assertEqual(os.listdir(self.loaded), [])
        self.assertTrue(os.path.exists(os.path.join(self.state, "ORCHESTRATOR-DISABLED")))

    def test_reinstall_refused_while_marker_exists(self):
        self.run_inst()
        self.run_inst("--uninstall")
        self.assertEqual(self.run_inst(), 3)
        self.assertFalse(os.path.exists(os.path.join(self.agents, LABELS[0] + ".plist")))
        self.assertEqual(os.listdir(self.loaded), [])

    def test_host_flag_cannot_claim_the_mini(self):
        with mock.patch.object(I.socket, "gethostname", return_value="Phills-MacBook-Pro.local"):
            rc = I.main(["--host", "Phills-Mac-mini.local"], agents=self.agents, state=self.state,
                        launchctl=self.stub)
        self.assertNotEqual(rc, 0)
        self.assertFalse(os.path.exists(self.agents))
        self.assertFalse(os.path.exists(self.calls))

    def test_path_flags_cannot_dodge_the_disabled_marker(self):
        home = os.path.join(self.tmp.name, "home")
        os.makedirs(os.path.join(home, ".local", "state", "orchestrator"))
        open(os.path.join(home, ".local", "state", "orchestrator", "ORCHESTRATOR-DISABLED"), "w").close()
        alt = os.path.join(self.tmp.name, "alternate-state")
        for flags in (["--state-dir", alt], ["--agents-dir", self.agents], ["--launchctl", self.stub]):
            with mock.patch.object(I, "HOME", home), \
                    mock.patch.object(I.socket, "gethostname", return_value="Phills-Mac-mini.local"):
                rc = I.main(["--agents-dir", self.agents, "--state-dir", alt, "--launchctl", self.stub])
                rc_one = I.main(flags)
            self.assertEqual(rc, 2)
            self.assertEqual(rc_one, 2)
            self.assertFalse(os.path.exists(self.agents))
            self.assertFalse(os.path.exists(self.calls))

    def test_other_hosts_do_nothing(self):
        self.assertEqual(self.run_inst(host="Phills-MacBook-Pro.local"), 0)
        self.assertFalse(os.path.exists(self.agents))
        self.assertFalse(os.path.exists(self.calls))

    def test_other_hosts_never_ask_for_a_uid(self):
        # Windows has no os.getuid, so asking before the host check stopped the installer there
        # (UNI-3639). Here the question itself is the failure, so this is red on every machine.
        asked = []
        with mock.patch.object(I.os, "getuid", create=True, side_effect=lambda: asked.append(1) or 501):
            rc = self.run_inst(host="PHILL_DESKTOP")
        self.assertEqual((rc, asked), (0, []))
        self.assertFalse(os.path.exists(self.agents))

    def test_a_windows_machine_named_like_the_mini_is_not_the_mini(self):
        if hasattr(I.os, "getuid"):                     # take it away, as on Windows, and put it back
            self.addCleanup(setattr, I.os, "getuid", I.os.getuid)
            del I.os.getuid
        try:
            rc = self.run_inst(host="Phills-Mac-mini-PC")
        except AttributeError as e:
            self.fail("the installer asked for a uid where there is none: %s" % e)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.agents))
        self.assertFalse(os.path.exists(self.calls))


if __name__ == "__main__":
    unittest.main()
