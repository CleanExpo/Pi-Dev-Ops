#!/usr/bin/env python3
"""Regression tests for estate-tidy's destructive steps and its installer.

Each test plants the input an independent review (Codex, 01/11/2026, head 640da9de) used to
show data loss, then asserts the data survives:
  - temp sweep through a symlinked scratch root deleted the link target's files;
  - a listening service run from /tmp was classified throwaway and SIGKILLed mid-write;
  - a sessions-mode file with a newline injected a second ExecStart into a root unit;
  - an installer destination that was a symlink overwrote the file it pointed at.
Also runs the script's own --selftest so CI exercises it on every change.
"""
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


et = load("estate_tidy_under_test", HERE / "estate_tidy.py")
inst = load("install_estate_tidy_under_test", HERE / "install" / "install_estate_tidy.py")
HOUR = 3600


def aged(path, hours):
    t = time.time() - hours * HOUR
    os.utime(path, (t, t))


class CanonicalScript(unittest.TestCase):
    def test_optional_paths_preserve_precedence_and_propagate_other_errors(self):
        from unittest.mock import Mock, patch
        denied = Mock(); denied.exists.side_effect = PermissionError("other account")
        missing = Mock(); missing.exists.return_value = False
        available = Mock(); available.exists.return_value = True
        with patch.object(inst, "_CANON", [denied, missing, available]):
            self.assertIs(inst.canonical_script(), available)
        with patch.object(inst, "_CANON", [denied, missing]):
            self.assertEqual(inst.canonical_script(), inst.HERE / "estate_tidy.py")
        broken = Mock(); broken.exists.side_effect = OSError("I/O error")
        with patch.object(inst, "_CANON", [broken]):
            with self.assertRaises(OSError):
                inst.canonical_script()


class TempSweep(unittest.TestCase):
    def run_gc(self, roots):
        saved = et.tmp_roots
        et.tmp_roots = lambda R: roots
        try:
            R = types.SimpleNamespace(machine="macbook", dry=False, agent=None, report={"disk_actions": []})
            et.tmp_gc(R)
            return R.report["disk_actions"][-1]
        finally:
            et.tmp_roots = saved

    def test_symlinked_root_is_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d, "owner-data")
            target.mkdir()
            keep = target / "owner-data.txt"
            keep.write_text("not scratch")
            aged(keep, 72)
            link = Path(d, "claude-review-link")
            link.symlink_to(target, target_is_directory=True)
            self.run_gc([(link, 24 * HOUR)])
            self.assertTrue(keep.exists(), "file behind a symlinked temp root was deleted")

    def test_real_root_still_swept(self):
        # positive control: the sweep still deletes old scratch under a real root
        with tempfile.TemporaryDirectory() as d:
            root = Path(d, "claude-real")
            root.mkdir()
            old = root / "scratch.txt"
            old.write_text("x")
            aged(old, 72)
            fresh = root / "fresh.txt"
            fresh.write_text("y")
            act = self.run_gc([(root, 24 * HOUR)])
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists())
            self.assertEqual(act["deleted"], 1)


class ProcessClassifier(unittest.TestCase):
    base = {"ppid": 1, "age_s": 4 * HOUR, "user": "u"}

    def test_listening_temp_script_is_left_alone(self):
        kill, why = et.kill_candidate(dict(self.base, cmd="python3 /private/tmp/svc/server.py"), {8123}, set(), 9)
        self.assertFalse(kill, why)

    def test_listening_bridge_child_temp_script_is_left_alone(self):
        info = dict(self.base, ppid=55, age_s=13 * HOUR, bridge_child="desktop-commander",
                    cmd="node /tmp/lanes/server.cjs")
        kill, why = et.kill_candidate(info, {4000}, set(), 9)
        self.assertFalse(kill, why)

    def test_stdlib_preview_server_still_stopped(self):
        info = dict(self.base, cmd="python3 -m http.server 8878 --directory /tmp/l")
        self.assertTrue(et.kill_candidate(info, {8878}, set(), 9)[0])

    def test_quiet_temp_script_still_stopped(self):
        self.assertTrue(et.kill_candidate(dict(self.base, cmd="python3 /tmp/lanes/run.py"), set(), set(), 9)[0])

    def test_names_containing_a_dev_marker_are_not_dev_servers(self):
        # every kill rule matched raw substrings: "invite" holds "vite", "revitest" holds "vitest", ...
        services = ["/usr/local/bin/node /opt/prod/invite-api/index.js",
                    "node /srv/webpackage-store/server.js",
                    "node /srv/nodemonitor/app.js",
                    "node /srv/storybookings/index.js",
                    "node /srv/next-serverless-shim/index.js",
                    "node /srv/revitest-reports/index.js",
                    "node /srv/app/index.js --devtools",
                    "/opt/chromatic-sync/bin/sync --headless",
                    "node /srv/ms-playwright-docs/helper.js"]
        for cmd in services:
            kill, why = et.kill_candidate(dict(self.base, cmd=cmd), {3000}, set(), 9)
            self.assertFalse(kill, "%s -> %s" % (cmd, why))

    def test_real_dev_servers_still_stopped(self):
        devs = ["node /x/node_modules/.bin/vite --port 5173",
                "node /x/node_modules/vite/bin/vite.js",
                "node /x/node_modules/.bin/webpack serve",
                "node /x/node_modules/.bin/nodemon src/index.ts",
                "node /x/node_modules/.bin/storybook dev -p 6006",
                "node /x/node_modules/.bin/next dev -p 3001",
                "next-server (v16.4.2)",
                "node /x/node_modules/.bin/astro dev",
                "node /x/server.js dev"]
        for cmd in devs:
            kill, why = et.kill_candidate(dict(self.base, cmd=cmd), {5173}, set(), 9)
            self.assertTrue(kill, "%s -> %s" % (cmd, why))


class StopProcess(unittest.TestCase):
    @staticmethod
    def reaper(p):
        def wait(pid, secs):
            try:
                p.wait(timeout=secs)
                return True
            except subprocess.TimeoutExpired:
                return False
        return wait

    # A ceiling for a loaded runner, not a delay: the wait ends as soon as the job says it is ready.
    READY_LIMIT_S = 60

    def wait_until_ready(self, p, ready, limit):
        end = time.monotonic() + limit
        while not ready.exists():
            if p.poll() is not None:
                self.fail("job exited with %s before it was ready" % p.returncode)
            if time.monotonic() >= end:
                self.fail("job never signalled ready within %s s" % limit)
            time.sleep(0.02)

    def stop_a_job_and_check_state(self, startup="", limit=READY_LIMIT_S):
        """Run a job holding unsaved state in a try block and stop it once it is inside that block.
        A fixed sleep cannot promise that: interrupted any earlier, its finally never runs (UNI-3781)."""
        with tempfile.TemporaryDirectory() as d:
            state = Path(d, "state.txt")
            ready = Path(d, "ready")
            script = Path(d, "job.py")
            script.write_text("import time\n%stry:\n    open(%r, 'w').close()\n    while True: time.sleep(0.1)\n"
                              "finally:\n    open(%r, 'w').write('saved')\n" % (startup, str(ready), str(state)))
            p = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.wait_until_ready(p, ready, limit)
                sig = et.stop_process(p.pid, wait=self.reaper(p))
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            self.assertEqual(state.read_text() if state.exists() else "", "saved",
                             "pending state lost; stopped with %s" % sig)

    def test_python_script_runs_its_finally_block(self):
        self.stop_a_job_and_check_state()

    def test_a_slow_starting_job_is_waited_for(self):
        # what a loaded runner does: the job is nowhere near its try block half a second after it starts
        self.stop_a_job_and_check_state(startup="time.sleep(2)\n")

    def test_a_job_that_never_signals_ready_fails_by_name(self):
        with self.assertRaisesRegex(AssertionError, "never signalled ready within 1 s"):
            self.stop_a_job_and_check_state(startup="while True: time.sleep(0.1)\n", limit=1)

    def test_a_job_that_dies_before_ready_fails_by_name(self):
        with self.assertRaisesRegex(AssertionError, "exited with 3 before it was ready"):
            self.stop_a_job_and_check_state(startup="raise SystemExit(3)\n")


class InstallerMode(unittest.TestCase):
    def test_valid_modes(self):
        for m in ("off", "dry", "on"):
            self.assertEqual(inst.parse_mode(m + "\n"), m)

    def test_injected_directive_refused(self):
        for bad in ("off\nExecStart=/bin/true\n", "on ExecStart=/x", "", "ON", "dry\n\n--x"):
            self.assertIsNone(inst.parse_mode(bad), repr(bad))


class InstallerWrite(unittest.TestCase):
    # literal, so the suite still loads (and fails test by test) against an installer without SVC_OWNER
    OWN = "Description=estate-tidy 2-hourly settle, handoff and cleanup pass"
    UNIT = "[Unit]\n%s\n[Service]\nExecStart=/bin/true\n" % OWN

    def test_symlink_destination_refused(self):
        with tempfile.TemporaryDirectory() as d:
            other = Path(d, "unrelated.txt")
            other.write_text("original")
            link = Path(d, "estate-tidy.service")
            link.symlink_to(other)
            with self.assertRaises(inst.RefusedWrite):
                inst.write_if_changed(link, self.UNIT, False, [], self.OWN)
            self.assertEqual(other.read_text(), "original")
            self.assertTrue(link.is_symlink())

    def test_symlink_to_an_owned_looking_file_refused(self):
        # the symlink rule must hold on its own, not only because the target lacks the owner line
        with tempfile.TemporaryDirectory() as d:
            other = Path(d, "elsewhere.service")
            other.write_text(self.UNIT.replace("/bin/true", "/bin/false"))
            link = Path(d, "estate-tidy.service")
            link.symlink_to(other)
            with self.assertRaises(inst.RefusedWrite):
                inst.write_if_changed(link, self.UNIT, False, [], self.OWN)
            self.assertIn("/bin/false", other.read_text())

    def test_foreign_file_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "com.unite.estate-tidy.plist")
            p.write_text("someone else's job")
            with self.assertRaises(inst.RefusedWrite):
                inst.write_if_changed(p, self.UNIT, False, [], self.OWN)
            self.assertEqual(p.read_text(), "someone else's job")

    def test_file_that_only_mentions_the_name_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "com.other.plist")
            p.write_text("# mentions estate-tidy and estate_tidy in a comment\n<plist>other</plist>\n")
            for owner, text in ((self.OWN, self.UNIT),
                                (inst.plist_owner(inst.LABEL), inst.plist(inst.LABEL, ["/x"], minute=0, logdir="/l"))):
                with self.assertRaises(inst.RefusedWrite):
                    inst.write_if_changed(p, text, False, [], owner)
            self.assertIn("<plist>other</plist>", p.read_text())

    def test_owner_line_is_what_every_writer_emits(self):
        # each call site's owner line must be in what it writes, or every update would refuse its own file
        self.assertIn(inst.plist_owner(inst.LABEL), inst.plist(inst.LABEL, ["/x"], minute=0, logdir="/l").splitlines())
        self.assertIn(inst.SCRIPT_OWNER, (HERE / "estate_tidy.py").read_text().splitlines())

    def test_owned_file_replaced_and_new_file_written(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "estate-tidy.service")
            changed = []
            v2 = self.UNIT.replace("/bin/true", "/bin/v2")
            self.assertTrue(inst.write_if_changed(p, self.UNIT, False, changed, self.OWN))
            self.assertTrue(inst.write_if_changed(p, v2, False, changed, self.OWN))
            self.assertEqual(p.read_text(), v2)
            self.assertFalse(inst.write_if_changed(p, v2, False, changed, self.OWN))


class PruneExpiry(unittest.TestCase):
    """12/11/2026: a 2-hourly run pruned 19 worktree records while their folders were being
    moved to another drive. A record whose folder vanished recently must survive."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        g = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(g + ["init", "-q"], check=True)
        subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "init"], check=True)
        self.wt = self.tmp / "wt"
        subprocess.run(g + ["worktree", "add", "-q", str(self.wt)], check=True)
        self.admin = self.repo / ".git" / "worktrees" / "wt"
        self.assertTrue(self.admin.is_dir())
        os.rename(str(self.wt), str(self.tmp / "wt-moved"))  # folder gone: mid-move or unmounted
        self.errors = []
        self.R = types.SimpleNamespace(dry=False, agent=None, report={"worktrees": {"pruned": []}},
                                       err=lambda *a: self.errors.append(a))

    def tearDown(self):
        import shutil
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def age_admin(self, hours=48):
        for f in self.admin.iterdir():
            aged(f, hours)
        aged(self.admin, hours)

    def test_recently_missing_worktree_keeps_its_record(self):
        et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "record pruned while its folder was only briefly missing")

    def test_old_worktree_freshly_missing_keeps_its_record(self):
        # Codex review of 05c2660d: --expire reads the admin files' age, so an idle worktree whose
        # folder vanished a minute ago was pruned at once. The hold must cover it.
        self.age_admin()
        et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "an idle worktree's record pruned the moment its folder moved")
        self.assertTrue((self.admin / "locked").is_file())
        self.assertEqual(self.errors, [])

    def test_record_missing_over_a_day_is_pruned(self):
        self.age_admin()
        et.prune_worktrees(self.R, self.repo)
        et.prune_worktrees(self.R, self.repo, now=time.time() + 25 * 3600)
        self.assertFalse(self.admin.is_dir(), "a record missing for over a day must still be cleaned up")

    def test_record_missing_just_under_a_day_is_kept(self):
        # Codex review of 469eaef9: the stamp was rounded down, so the hold ended up to 1 s early.
        self.age_admin()
        first = int(time.time()) + 0.9
        et.prune_worktrees(self.R, self.repo, now=first)
        et.prune_worktrees(self.R, self.repo, now=first + 24 * 3600 - 0.5)
        self.assertTrue(self.admin.is_dir(), "record pruned before its folder was missing for 24 h")

    def test_folder_back_lifts_the_hold(self):
        et.prune_worktrees(self.R, self.repo)
        os.rename(str(self.tmp / "wt-moved"), str(self.wt))
        et.prune_worktrees(self.R, self.repo)
        self.assertFalse((self.admin / "locked").exists(), "hold left on a worktree whose folder came back")

    def test_someone_elses_lock_is_never_lifted(self):
        g = ["git", "-C", str(self.repo), "worktree", "lock", "--reason", "on the unplugged drive", str(self.wt)]
        subprocess.run(g, check=True)
        self.age_admin()
        et.prune_worktrees(self.R, self.repo, now=time.time() + 30 * 24 * 3600)
        self.assertTrue((self.admin / "locked").is_file(), "the tidy lifted a lock it did not write")

    def failing_git(self, word):
        real = et.git

        def fake(R, repo, *a, **kw):
            return (1, "planted failure") if word in a else real(R, repo, *a, **kw)
        return fake

    def test_failed_lock_skips_the_prune(self):
        # Codex review of 4d061348: a lock that failed was logged and the prune still ran.
        self.age_admin()
        with unittest.mock.patch.object(et, "git", self.failing_git("lock")):
            et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "record pruned after its hold could not be written")
        self.assertTrue(self.errors, "the failed lock was not reported")

    def test_failed_listing_skips_the_prune(self):
        self.age_admin()
        with unittest.mock.patch.object(et, "git", self.failing_git("list")):
            et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "record pruned when the worktree list could not be read")

    def vanish_at_prune(self):
        real = et.git

        def fake(R, repo, *a, **kw):
            if "prune" in a and self.wt.is_dir():
                os.rename(str(self.wt), str(self.tmp / "wt-moved"))  # folder moves mid-pass
            return real(R, repo, *a, **kw)
        return fake

    def test_folder_vanishing_during_the_pass_keeps_its_record(self):
        # Codex review of 1e85e2e1: a folder present at the safety listing and gone by the
        # prune itself lost its record. Every record must stay locked through the prune.
        os.rename(str(self.tmp / "wt-moved"), str(self.wt))
        self.age_admin()
        with unittest.mock.patch.object(et, "git", self.vanish_at_prune()):
            et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "record pruned when its folder moved during the pass")
        self.assertEqual(self.errors, [])

    def test_gate_refuses_when_a_hold_did_not_land(self):
        # The gate must read the real lock state, not trust a lock command's exit code.
        os.rename(str(self.tmp / "wt-moved"), str(self.wt))
        self.age_admin()
        vanish = self.vanish_at_prune()

        def fake(R, repo, *a, **kw):
            if "lock" in a and any(str(x).startswith(et.PASS_LOCK) for x in a):
                return 0, ""  # reports success, writes nothing
            return vanish(R, repo, *a, **kw)
        with unittest.mock.patch.object(et, "git", fake):
            et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "prune ran over a record whose hold never landed")

    def test_present_worktree_does_not_block_cleanup(self):
        g = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(g + ["worktree", "add", "-q", str(self.tmp / "wt2")], check=True)
        self.age_admin()
        et.prune_worktrees(self.R, self.repo)
        et.prune_worktrees(self.R, self.repo, now=time.time() + 25 * 3600)
        self.assertFalse(self.admin.is_dir(), "a present worktree stopped the cleanup of a day-old record")
        self.assertTrue((self.repo / ".git" / "worktrees" / "wt2").is_dir())
        self.assertFalse((self.repo / ".git" / "worktrees" / "wt2" / "locked").exists())
        self.assertEqual(self.errors, [])

    def test_present_worktree_is_left_unlocked(self):
        os.rename(str(self.tmp / "wt-moved"), str(self.wt))
        self.age_admin()
        et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir())
        self.assertFalse((self.admin / "locked").exists(), "pass hold left on a present worktree")
        self.assertEqual(self.errors, [])

    def test_leftover_pass_hold_on_missing_folder_becomes_a_dated_hold(self):
        reason = et.PASS_LOCK + "2026-01-01T00:00:00Z"
        g = ["git", "-C", str(self.repo), "worktree", "lock", "--reason", reason, str(self.wt)]
        subprocess.run(g, check=True)
        self.age_admin()
        et.prune_worktrees(self.R, self.repo)
        self.assertTrue(self.admin.is_dir(), "record pruned after a stopped run left its pass hold")
        self.assertTrue((self.admin / "locked").read_text().startswith(et.MISSING_LOCK))

    def lock_as(self, start, now):
        stamp = lambda h: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - h * 3600))
        reason = {"none": None, "foreign": "on the unplugged drive", "pass": et.PASS_LOCK + stamp(1),
                  "missing_old": et.MISSING_LOCK + stamp(26), "missing_new": et.MISSING_LOCK + stamp(1)}[start]
        if reason:
            subprocess.run(["git", "-C", str(self.repo), "worktree", "lock", "--reason", reason, str(self.wt)],
                           check=True)

    def set_folder(self, present):
        here, away = self.wt, self.tmp / "wt-moved"
        if present and away.is_dir():
            os.rename(str(away), str(here))
        if not present and here.is_dir():
            os.rename(str(here), str(away))

    def toggle_at_prune(self, toggle):
        return self.move_at(["prune"] if toggle else [])

    def move_at(self, points):
        """Flip the folder just before the named git calls of a pass: "safety" is the second
        `worktree list` (the fresh listing the gate reads), "prune" is the prune itself."""
        real, lists = et.git, [0]

        def fake(R, repo, *a, **kw):
            if "list" in a:
                lists[0] += 1
            if ("safety" in points and "list" in a and lists[0] == 2) or ("prune" in points and "prune" in a):
                self.set_folder(not self.wt.is_dir())
            return real(R, repo, *a, **kw)
        return fake

    def test_every_transition_prunes_only_after_24_h_continuously_missing(self):
        # Codex reviews of 1e85e2e1 and f7b03b5e found two more interleavings of one kind: a
        # record pruned without its folder being missing for 24 h straight. Walk them all.
        import itertools
        now = time.time()
        starts = ["none", "foreign", "pass", "missing_old", "missing_new"]
        # Codex review of 56cd4ca1: a released folder present at the safety listing and gone
        # again by the prune. Folder moves now happen at the safety listing, the prune, or both.
        moves = [(), ("safety",), ("prune",), ("safety", "prune")]
        for start, p1, mv, p2 in itertools.product(starts, [True, False], moves, [True, False]):
            with self.subTest(start=start, pass1_present=p1, moves=mv, pass2_present=p2):
                self.tearDown()
                self.setUp()
                self.set_folder(True)
                self.lock_as(start, now)
                self.age_admin()
                self.set_folder(p1)
                with unittest.mock.patch.object(et, "git", self.move_at(mv)):
                    et.prune_worktrees(self.R, self.repo, now=now)
                one_gone = not self.admin.is_dir()
                # pruning in pass 1 is allowed only for a record dated missing over 24 h whose
                # folder was missing at every observation of the pass
                ok1 = start == "missing_old" and not p1 and not mv
                self.assertTrue(ok1 or not one_gone, "pruned in pass 1")
                if ok1:
                    self.assertTrue(one_gone, "a record missing for over a day was never cleaned up")
                    continue
                self.set_folder(p2)
                et.prune_worktrees(self.R, self.repo, now=now + 60)
                self.assertTrue(self.admin.is_dir(), "pruned within a minute of a pass that could not prune it")
                if self.wt.is_dir():
                    lk = self.admin / "locked"
                    self.assertTrue(start == "foreign" or not lk.exists(), "tidy lock left on a present folder")
                self.assertEqual(self.errors, [])

    def test_dry_run_writes_no_lock(self):
        self.R.dry = True
        et.prune_worktrees(self.R, self.repo)
        self.assertFalse((self.admin / "locked").exists(), "a dry run changed git state")
        self.assertEqual(len(self.R.report["worktrees"]["held"]), 1)


class NarrowMergedRule(unittest.TestCase):
    """Phill, 12/11/2026, on the tidy removal rule: "yes, use the narrow rule only". A worktree whose
    head is not on any remote branch (its branch was squash-merged and deleted) counts as finished
    only when GitHub shows a MERGED pull request whose head commit equals the worktree's head.
    Merged at another head, open, closed unmerged or GitHub unreachable: kept. Every earlier safety
    check still keeps it. Nothing wider (age, merged under another head, ignored files)."""

    HEAD = "a" * 40

    # ---- the lookup: GitHub's answer, read strictly
    def lookup(self, gh_rc, gh_out, url="https://github.com/Owner/Repo.git"):
        calls = []

        def fake_run(cmd, cwd=None, timeout=120, user=None, env=None, inp=None):
            calls.append(list(cmd))
            if cmd[0] == "git":
                return 0, url
            return gh_rc, gh_out

        R = types.SimpleNamespace(agent=None)
        with unittest.mock.patch.object(et, "run", fake_run):
            got = et.merged_pr_at_head(R, "/r", self.HEAD)
        return got, calls

    @staticmethod
    def pulls(*prs):
        import json
        return json.dumps([{"number": n, "state": st, "merged_at": m, "head": {"sha": sha}} for n, st, m, sha in prs])

    def test_merged_at_the_same_head_is_merged(self):
        got, calls = self.lookup(0, self.pulls((7, "closed", "2026-11-01T00:00:00Z", self.HEAD)))
        self.assertIs(got, True)
        self.assertIn("repos/Owner/Repo/commits/%s/pulls" % self.HEAD, " ".join(calls[-1]))

    def test_merged_at_a_different_head_is_not(self):
        got, _ = self.lookup(0, self.pulls((7, "closed", "2026-11-01T00:00:00Z", "b" * 40)))
        self.assertIs(got, False)

    def test_open_pull_request_is_not(self):
        got, _ = self.lookup(0, self.pulls((7, "open", None, self.HEAD)))
        self.assertIs(got, False)

    def test_closed_unmerged_pull_request_is_not(self):
        got, _ = self.lookup(0, self.pulls((7, "closed", None, self.HEAD)))
        self.assertIs(got, False)

    def test_no_pull_request_is_not(self):
        got, _ = self.lookup(0, "[]")
        self.assertIs(got, False)

    def test_github_unreachable_is_unknown_never_merged(self):
        for rc, out in ((1, "error connecting to api.github.com"), (124, "timeout after 60s"),
                        (1, '{"message": "No commit found for SHA"}'), (0, "not json"),
                        (0, '{"message": "Bad credentials"}'), (0, '[{"merged_at": "x"}]')):
            got, _ = self.lookup(rc, out)
            self.assertIsNone(got, "rc=%s out=%r must read as unknown" % (rc, out))

    def test_not_a_github_remote_is_unknown(self):
        got, calls = self.lookup(0, self.pulls((7, "closed", "2026-11-01T00:00:00Z", self.HEAD)),
                                 url="/srv/git/repo.git")
        self.assertIsNone(got)
        self.assertFalse(any(c[0] == "gh" for c in calls), "GitHub asked about a non-GitHub remote")

    # ---- the decision: only after every other safety check
    BASE = {"fetch_ok": True, "recent_h": 48, "ancestor_main": False, "contained_remote": False}

    def test_decision_removes_only_on_true(self):
        ok, reason = et.decide_worktree(dict(self.BASE, pr_merged_head=True))
        self.assertTrue(ok)
        self.assertIn("merged pull request", reason)
        for v in (False, None, "1", 1):
            self.assertFalse(et.decide_worktree(dict(self.BASE, pr_merged_head=v))[0], repr(v))
        self.assertFalse(et.decide_worktree(dict(self.BASE))[0])

    def test_rule_applies_only_when_the_head_is_on_no_remote_branch(self):
        # Review round 2 (P2): with the branch still open on GitHub, a merged pull request at this head must not
        # remove the worktree; the narrow rule covers only a head that is on no remote branch.
        open_branch = dict(self.BASE, contained_remote=True, remote_branch_exists=True, pr_merged=False)
        self.assertFalse(et.decide_worktree(dict(open_branch, pr_merged_head=True))[0])

    def test_every_safety_check_still_keeps_it(self):
        for k, v in (("fetch_ok", False), ("locked", True), ("managed", "lives in a protected folder"),
                     ("in_ledger", True), ("dirty", "1 changed"), ("unsafe_ignored", [".env"]),
                     ("cwd_busy", True), ("recent_h", 2)):
            self.assertFalse(et.decide_worktree(dict(self.BASE, pr_merged_head=True, **{k: v}))[0], k)

    # ---- the pass: a real worktree in a throwaway repo, GitHub's answer faked
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        import shutil
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def build(self, tracked=False, push=False):
        g = ["-c", "user.name=t", "-c", "user.email=t@t"]
        base = Path(tempfile.mkdtemp(dir=str(self.tmp)))  # one fresh set per call
        bare = base / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        repo = base / "repo"
        subprocess.run(["git", "clone", "-q", str(bare), str(repo)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo)] + g + ["commit", "-q", "--allow-empty", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "HEAD:main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "remote", "set-head", "origin", "main"], check=True)
        wt = base / "wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feat", str(wt)], check=True)
        if tracked:
            (wt / "a.txt").write_text("tracked\n")
            subprocess.run(["git", "-C", str(wt), "add", "a.txt"], check=True)
        subprocess.run(["git", "-C", str(wt)] + g + ["commit", "-q", "--allow-empty", "-m", "work"], check=True)
        if push:  # branch still on GitHub, head contained in it: the older pr_merged rule decides
            subprocess.run(["git", "-C", str(wt), "push", "-q", "origin", "feat"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"], check=True)
        head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        admin = repo / ".git" / "worktrees" / "wt"
        for top, dirs, files in os.walk(str(admin)):  # logs/HEAD sits one level down
            for n in files:
                aged(os.path.join(top, n), 48)
        for f in (admin, wt):
            aged(f, 48)
        return repo, Path(os.path.realpath(str(wt))), head

    def run_pass(self, answer, dry=True, dirty=False, during_lookup=None, window=None, cwds_seq=None,
                 tracked=False, push=False):
        repo, wt, head = self.build(tracked=tracked, push=push)
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "exclude").write_text(".env\n")  # a local secret file git ignores
        if dirty:
            (wt / "notes.txt").write_text("local work")
        asked, events = [], []
        seq = list(cwds_seq or [[]])

        def github(h=None):
            events.append(("github",))
            asked.append(h)
            if during_lookup:
                during_lookup(wt)
            return answer

        real_git, real_run = et.git, et.run

        def git(R, cwd, *args, **kw):
            if args[:2] == ("remote", "get-url"):
                return 0, "https://github.com/o/r\n"
            events.append(("git", os.path.realpath(str(cwd)), args))
            if args[:2] == ("worktree", "remove") and window:
                window(wt)
            return real_git(R, cwd, *args, **kw)

        def run(cmd, *a, **kw):
            if list(cmd[:3]) == ["gh", "pr", "list"]:
                return 0, ("1\n" if github() else "0\n")
            return real_run(cmd, *a, **kw)

        def cwds(R):
            events.append(("processes",))
            return [str(c).replace("{wt}", str(wt)) for c in (seq.pop(0) if len(seq) > 1 else seq[0])]

        R = types.SimpleNamespace(dry=dry, agent=None, home=str(self.tmp), log=lambda *a: None,
                                  err=lambda *a: None,
                                  report={"worktrees": {"removed": [], "kept": [], "pruned": [], "held": []}})
        with unittest.mock.patch.object(et, "repo_checkouts", lambda R: {"r": [repo]}), \
                unittest.mock.patch.object(et, "process_cwds", cwds), \
                unittest.mock.patch.object(et, "merged_pr_at_head", lambda R, r, h: github(h), create=True), \
                unittest.mock.patch.object(et, "run", run), \
                unittest.mock.patch.object(et, "git", git):
            et.worktrees_step(R, "")
        self.repo, self.events = repo, events
        return R.report["worktrees"], wt, head, [h for h in asked if h]

    def registered(self, wt):
        out = subprocess.run(["git", "-C", str(self.repo), "worktree", "list", "--porcelain"],
                             capture_output=True, text=True).stdout
        return "worktree %s\n" % wt in out

    # ---- the removal itself: nothing that appears after the checks may be lost (review round 1, P1)
    def test_ignored_file_made_during_the_lookup_survives(self):
        rep, wt, _, _ = self.run_pass(True, dry=False, during_lookup=lambda w: (w / ".env").write_text("KEY=x"))
        self.assertEqual(rep["removed"], [], rep)
        self.assertEqual((wt / ".env").read_text(), "KEY=x", "a local ignored file was deleted")
        self.assertTrue(self.registered(wt), "the kept worktree must be back where it was, still registered")
        self.assertIn("changed during the check", rep["kept"][0]["reason"])

    def test_commit_made_during_the_lookup_keeps_it(self):
        def commit(w):
            subprocess.run(["git", "-C", str(w), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                            "--allow-empty", "-m", "new local work"], check=True)
        rep, wt, head, _ = self.run_pass(True, dry=False, during_lookup=commit)
        self.assertEqual(rep["removed"], [], rep)
        self.assertTrue(wt.exists())
        now = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertNotEqual(now, head)
        self.assertTrue(self.registered(wt))

    def test_github_host_must_be_exactly_github_com(self):
        for url in ("git@evilgithub.com:o/r.git", "https://notgithub.com/o/r", "https://evil.example/github.com/o/r",
                    "git@github.com.evil.example:o/r.git", "https://github.com＠evil.example/o/r",
                    "git@github.com＠evil.example:o/r.git", "https://github.com@evil.example/o/r",
                    "https://evil.example?github.com/o/r", " https://github.com/o/r/../../x/y"):
            calls = []
            with unittest.mock.patch.object(et, "git", lambda R, c, *a, **k: (0, url + "\n")), \
                    unittest.mock.patch.object(et, "run", lambda *a, **k: calls.append(a) or (0, "[]")):
                self.assertIsNone(et.merged_pr_at_head(types.SimpleNamespace(agent=None), "/r", "a" * 40), url)
            self.assertEqual(calls, [], url)
        for url, slug in (("git@github.com:o/r.git", "o/r"), ("https://github.com/o/r", "o/r"),
                          ("https://github.com/o/my.repo.git", "o/my.repo"), ("ssh://git@github.com/o/r.git", "o/r")):
            calls = []
            with unittest.mock.patch.object(et, "git", lambda R, c, *a, **k: (0, url + "\n")), \
                    unittest.mock.patch.object(et, "run", lambda *a, **k: calls.append(a[0]) or (0, "[]")):
                self.assertIs(et.merged_pr_at_head(types.SimpleNamespace(agent=None), "/r", "a" * 40), False, url)
            self.assertEqual(calls[0][2], "repos/%s/commits/%s/pulls" % (slug, "a" * 40), url)

    def test_pass_removes_a_worktree_merged_at_its_head(self):
        rep, wt, head, asked = self.run_pass(True)
        self.assertEqual([e["path"] for e in rep["removed"]], [str(wt)], rep)
        self.assertEqual(asked, [head], "GitHub must be asked about the worktree's exact head")

    def test_pass_removes_it_for_real_when_not_dry(self):
        rep, wt, _, _ = self.run_pass(True, dry=False)
        self.assertEqual(len(rep["removed"]), 1, rep)
        self.assertFalse(wt.exists(), "a worktree merged at its exact head should be removed")

    def test_pass_keeps_it_when_github_says_no_or_cannot_say(self):
        for answer in (False, None):
            rep, wt, _, _ = self.run_pass(answer, dry=False)
            self.assertEqual(rep["removed"], [], answer)
            self.assertTrue(wt.exists(), answer)
            self.assertIn("not on any remote branch", rep["kept"][0]["reason"])

    def test_pass_keeps_a_dirty_worktree_even_when_merged(self):
        rep, wt, _, _ = self.run_pass(True, dry=False, dirty=True)
        self.assertEqual(rep["removed"], [])
        self.assertTrue((wt / "notes.txt").exists())


    # ---- one owner for every removal
    # Lead chat, 12/11/2026 18:32: every removal (the older pr_merged rule and the narrow rule) goes through
    # one function that owns the order: the last GitHub call, then the live-process check, then a re-read of
    # exact HEAD, status and ignored files, a fresh decision, and the removal at once. Review round 1's P1 (a
    # .env or commit made during the GitHub lookup was lost) exists on main 70ff48ee through gh pr list too.

    OWNER = "remove_worktree_after_recheck"

    def test_no_rule_calls_git_worktree_remove_directly(self):
        import ast
        tree = ast.parse((HERE / "estate_tidy.py").read_text())
        where = []
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Call):
                        consts = [x.value for x in node.args if isinstance(x, ast.Constant)]
                        if any(consts[i:i + 2] == ["worktree", "remove"] for i in range(len(consts))):
                            where.append(fn.name)
        self.assertEqual(sorted(set(where)), [self.OWNER], "git worktree remove called from %s" % where)
        step = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "worktrees_step")
        called = {n.func.id for n in ast.walk(step) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertIn(self.OWNER, called)

    def assert_order(self, wt):
        ev, w = self.events, str(wt)
        rm = [i for i, e in enumerate(ev) if e[0] == "git" and e[2][:2] == ("worktree", "remove")]
        self.assertEqual(len(rm), 1, ev)
        last_gh = max(i for i, e in enumerate(ev) if e[0] == "github")
        after = ev[last_gh + 1:rm[0]]
        self.assertFalse(any(e[0] == "github" for e in after))

        def first(pred):
            hits = [i for i, e in enumerate(after) if pred(e)]
            self.assertTrue(hits, "missing after the last GitHub call: %s" % after)
            return hits[0]
        on_wt = lambda e, *a: e[0] == "git" and e[1] == w and e[2][:len(a)] == a  # noqa: E731
        ps = first(lambda e: e[0] == "processes")
        head = first(lambda e: on_wt(e, "rev-parse", "HEAD"))
        status = first(lambda e: on_wt(e, "--no-optional-locks", "status", "--porcelain"))
        ignored = first(lambda e: on_wt(e, "ls-files", "--others", "--ignored"))
        self.assertLess(ps, min(head, status, ignored), "the live-process check must come before the re-read")

    def test_narrow_rule_rereads_after_github_then_removes_at_once(self):
        rep, wt, _, _ = self.run_pass(True, dry=False)
        self.assertEqual(len(rep["removed"]), 1, rep)
        self.assert_order(wt)

    def test_older_pr_merged_rule_rereads_after_github_then_removes_at_once(self):
        rep, wt, _, _ = self.run_pass(True, dry=False, push=True)
        self.assertEqual(len(rep["removed"]), 1, rep)
        self.assertIn("branch merged or deleted", rep["removed"][0]["reason"])
        self.assert_order(wt)

    def test_older_pr_merged_rule_keeps_a_file_made_during_its_github_call(self):
        rep, wt, _, _ = self.run_pass(True, dry=False, push=True,
                                      during_lookup=lambda w: (w / ".env").write_text("KEY=x"))
        self.assertEqual(rep["removed"], [], rep)
        self.assertEqual((wt / ".env").read_text(), "KEY=x", "a local ignored file was deleted (gap on main)")
        self.assertIn("changed during the check", rep["kept"][0]["reason"])

    def test_older_pr_merged_rule_keeps_a_commit_made_during_its_github_call(self):
        def commit(w):
            subprocess.run(["git", "-C", str(w), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                            "--allow-empty", "-m", "new local work"], check=True)
        rep, wt, _, _ = self.run_pass(True, dry=False, push=True, during_lookup=commit)
        self.assertEqual(rep["removed"], [], rep)
        self.assertTrue(wt.exists())

    def test_a_process_that_moved_in_since_the_first_look_keeps_it(self):
        # the existing check (process_cwds) is asked again just before the re-read; no new check is written
        rep, wt, _, _ = self.run_pass(True, dry=False, cwds_seq=[[], ["{wt}/src"]])
        self.assertEqual(rep["removed"], [], rep)
        self.assertIn("running process", rep["kept"][0]["reason"])
        self.assertTrue(self.registered(wt))
        rep, wt, _, _ = self.run_pass(True, dry=False, cwds_seq=[[], ["{wt}-other", "/elsewhere"]])
        self.assertEqual(len(rep["removed"]), 1, "an unrelated process must not keep it: %s" % rep)

    # ---- the last moment: from the end of the re-read to git's own removal (known limits, measured)
    def test_window_commit_stays_reachable_on_its_branch(self):
        made = {}

        def commit(w):
            subprocess.run(["git", "-C", str(w), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                            "--allow-empty", "-m", "made in the last moment"], check=True)
            made["sha"] = subprocess.run(["git", "-C", str(w), "rev-parse", "HEAD"], capture_output=True,
                                         text=True).stdout.strip()
        rep, wt, head, _ = self.run_pass(True, dry=False, window=commit)
        self.assertEqual(len(rep["removed"]), 1, rep)
        tip = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "refs/heads/feat"], capture_output=True,
                             text=True).stdout.strip()
        self.assertEqual(tip, made["sha"], "the branch must keep the commit made in the window")
        self.assertNotEqual(tip, head)

    def test_window_untracked_file_git_refuses_and_keeps_it(self):
        rep, wt, _, _ = self.run_pass(True, dry=False, window=lambda w: (w / "new.txt").write_text("x"))
        self.assertEqual(rep["removed"], [], rep)
        self.assertEqual((wt / "new.txt").read_text(), "x")
        self.assertIn("git refused", rep["kept"][0]["reason"])
        self.assertTrue(self.registered(wt))

    def test_window_modified_tracked_file_git_refuses_and_keeps_it(self):
        rep, wt, _, _ = self.run_pass(True, dry=False, tracked=True,
                                      window=lambda w: (w / "a.txt").write_text("changed\n"))
        self.assertEqual(rep["removed"], [], rep)
        self.assertEqual((wt / "a.txt").read_text(), "changed\n")
        self.assertIn("git refused", rep["kept"][0]["reason"])

    def test_known_limit_an_ignored_file_written_in_the_window_is_deleted(self):
        # Pinned so the limit cannot change silently: plain `git worktree remove` deletes ignored files.
        # If this starts failing, the limit has closed: update SKILL.md and the PR's known limits.
        rep, wt, _, _ = self.run_pass(True, dry=False, window=lambda w: (w / ".env").write_text("late"))
        self.assertEqual(len(rep["removed"]), 1, rep)
        self.assertFalse((wt / ".env").exists())


class InFileSelftest(unittest.TestCase):
    def test_selftest_passes(self):
        r = subprocess.run([sys.executable, str(HERE / "estate_tidy.py"), "--selftest"],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


GUARDIAN_JOBS_LIB = HERE.parent / "guardian" / "scripts" / "jobs_lock.py"


class MainCopyBase(unittest.TestCase):
    """Throwaway origin + clone in a temp folder. Never a real project copy: every root is passed in."""

    def setUp(self):
        import argparse
        self.argparse = argparse
        td = tempfile.TemporaryDirectory(prefix="tidy-main-")
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        cfg = self.tmp / "gitconfig"
        cfg.write_text("")
        env = {"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1", "ESTATE_TIDY_STATE": str(self.tmp / "state"),
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_TERMINAL_PROMPT": "0"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)

        def restore():
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)
        self.origin = self.tmp / "origin.git"
        self.g(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.seed = self.tmp / "seed"
        self.g(self.tmp, "clone", "-q", str(self.origin), str(self.seed))
        self.commit(self.seed, "a.txt", "one\n")
        self.g(self.seed, "push", "-q", "origin", "main")
        (self.tmp / "code").mkdir()
        (self.tmp / "manifests").mkdir()
        self.copy = self.tmp / "code" / "proj"
        self.g(self.tmp, "clone", "-q", str(self.origin), str(self.copy))
        self.commit(self.seed, "a.txt", "two\n")          # GitHub moves on; the copy is now one behind
        self.g(self.seed, "push", "-q", "origin", "main")
        self.remote_head = self.g(self.seed, "rev-parse", "HEAD")
        self.start_head = self.head()

    def g(self, cwd, *a):
        r = subprocess.run(["git"] + list(a), cwd=str(cwd), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, "git %s: %s" % (" ".join(a), r.stdout + r.stderr))
        return r.stdout.strip()

    def commit(self, repo, name, text):
        (repo / name).write_text(text)
        self.g(repo, "add", name)
        self.g(repo, "commit", "-q", "-m", "edit " + name)

    def head(self):
        return self.g(self.copy, "rev-parse", "HEAD")

    def step(self, mode="on", cwd_scan=None, dry=False, jobs=None):
        R = et.Run(self.argparse.Namespace(dry_run=dry, machine="mini"))
        rows = et.main_copies_step(R, mode, code_root=str(self.tmp / "code"), manifests=str(self.tmp / "manifests"),
                                   jobs=jobs, jobs_lib=str(GUARDIAN_JOBS_LIB),
                                   cwd_scan=cwd_scan if cwd_scan is not None else (set(), True), known={})
        by = {os.path.basename(r["path"]): r for r in rows}
        self.assertIn("proj", by, rows)
        return by["proj"], R

    def assert_untouched(self, row, reason, head=None):
        self.assertEqual(row["state"], "reported", row)
        self.assertEqual(row["reason"], reason, row)
        self.assertEqual(self.head(), head or self.start_head)


class MainCopyCatchUp(MainCopyBase):
    def test_stale_clean_clone_is_fast_forwarded(self):
        row, R = self.step()
        self.assertEqual(row["state"], "fast-forwarded", row)
        self.assertEqual(row["behind"], 1)
        self.assertEqual(self.head(), self.remote_head)
        self.assertEqual((self.copy / "a.txt").read_text(), "two\n")
        self.assertEqual(R.report["errors"], [])

    def test_dry_mode_changes_nothing(self):
        row, _ = self.step(mode="dry")
        self.assertEqual(row["state"], "would fast-forward", row)
        self.assertEqual(self.head(), self.start_head)
        row, _ = self.step(mode="on", dry=True)  # global --dry-run wins over an "on" mode
        self.assertEqual(row["state"], "would fast-forward", row)
        self.assertEqual(self.head(), self.start_head)

    def test_level_copy_reads_level(self):
        self.g(self.copy, "pull", "-q", "--ff-only")
        row, _ = self.step()
        self.assertEqual(row["state"], "level", row)

    def test_modified_tracked_file_is_untouched(self):
        (self.copy / "a.txt").write_text("local edit\n")
        row, _ = self.step()
        self.assert_untouched(row, "dirty")
        self.assertEqual((self.copy / "a.txt").read_text(), "local edit\n")

    def test_staged_file_is_untouched(self):
        (self.copy / "b.txt").write_text("staged\n")
        self.g(self.copy, "add", "b.txt")
        row, _ = self.step()
        self.assert_untouched(row, "dirty")

    def test_unpushed_commit_is_untouched(self):
        self.commit(self.copy, "c.txt", "mine\n")
        mine = self.head()
        row, _ = self.step()
        self.assert_untouched(row, "unpushed commit", head=mine)
        self.assertEqual((self.copy / "c.txt").read_text(), "mine\n")

    def test_other_branch_is_untouched(self):
        self.g(self.copy, "switch", "-q", "-c", "feature")
        row, _ = self.step()
        self.assert_untouched(row, "wrong branch")
        self.assertEqual(self.g(self.copy, "branch", "--show-current"), "feature")
        self.assertEqual(self.g(self.copy, "rev-parse", "main"), self.start_head)

    def test_fetch_failure_is_reported_as_failed_never_level(self):
        self.g(self.copy, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        row, _ = self.step()
        self.assert_untouched(row, "fetch failed")
        self.assertNotEqual(row["state"], "level")
        self.assertIsNone(row["behind"])

    def test_default_branch_mismatch_is_untouched(self):
        self.g(self.seed, "push", "-q", "origin", "main:feat-default")
        self.g(self.origin, "symbolic-ref", "HEAD", "refs/heads/feat-default")
        row, _ = self.step()
        self.assert_untouched(row, "default-branch mismatch")

    def test_live_process_is_untouched(self):
        row, _ = self.step(cwd_scan=({str(self.copy / "src")}, True))
        self.assert_untouched(row, "live service")

    def test_unproven_live_scan_is_untouched(self):
        row, _ = self.step(cwd_scan=(set(), False))
        self.assert_untouched(row, "live check failed")

    def test_carve_out_is_untouched(self):
        (self.tmp / "manifests" / "X.tsv").write_text(
            "# canonical: x\nid1\tcarve-out\t%s\t-\tdone\tlive service area\n" % self.copy)
        row, _ = self.step()
        self.assert_untouched(row, "carve-out")

    def test_estate_stop_is_untouched(self):
        (self.tmp / "manifests" / "STOP").write_text("")
        row, _ = self.step()
        self.assert_untouched(row, "estate stop")

    def test_merge_in_progress_is_untouched(self):
        gd = Path(self.g(self.copy, "rev-parse", "--absolute-git-dir"))
        (gd / "MERGE_HEAD").write_text(self.remote_head + "\n")
        row, _ = self.step()
        self.assert_untouched(row, "operation in progress")

    def test_local_ignored_file_is_never_overwritten(self):
        # git overwrites an IGNORED local file without a word when the incoming commit tracks that path
        self.commit(self.seed, ".gitignore", ".env\n")
        self.g(self.seed, "push", "-q", "origin", "main")
        self.g(self.copy, "pull", "-q", "--ff-only")
        (self.copy / ".env").write_text("LOCAL ONLY\n")
        (self.seed / ".env").write_text("from github\n")
        self.g(self.seed, "add", "-f", ".env")
        self.g(self.seed, "commit", "-q", "-m", "track .env")
        self.g(self.seed, "push", "-q", "origin", "main")
        before = self.head()
        row, _ = self.step()
        self.assert_untouched(row, "would overwrite a local file", head=before)
        self.assertEqual((self.copy / ".env").read_text(), "LOCAL ONLY\n")

    def test_ignored_file_created_after_the_check_is_kept(self):
        # review round 2: the file appears between the pre-check and the merge. git itself must refuse.
        self.commit(self.seed, ".gitignore", ".env\n")
        self.g(self.seed, "push", "-q", "origin", "main")
        self.g(self.copy, "pull", "-q", "--ff-only")
        (self.seed / ".env").write_text("from github\n")
        self.g(self.seed, "add", "-f", ".env")
        self.g(self.seed, "commit", "-q", "-m", "track .env")
        self.g(self.seed, "push", "-q", "origin", "main")
        before = self.head()
        real = et.main_copy_clobbers

        def check_then_race(*a, **kw):
            found = real(*a, **kw)
            (self.copy / ".env").write_text("LOCAL ONLY\n")   # created after the check saw nothing
            return found
        et.main_copy_clobbers = check_then_race
        self.addCleanup(setattr, et, "main_copy_clobbers", real)
        row, _ = self.step()
        self.assert_untouched(row, "git refused the fast-forward", head=before)
        self.assertEqual((self.copy / ".env").read_text(), "LOCAL ONLY\n")

    def test_repo_hooks_do_not_run(self):
        hook = self.copy / ".git" / "hooks" / "post-merge"
        marker = self.tmp / "hook-ran"
        hook.write_text("#!/bin/sh\ntouch '%s'\n" % marker)
        hook.chmod(0o755)
        row, _ = self.step()
        self.assertEqual(row["state"], "fast-forwarded", row)
        self.assertFalse(marker.exists(), "a repo hook ran during the unattended fast-forward")

    def test_reported_copies_are_not_errors(self):
        (self.copy / "a.txt").write_text("local edit\n")
        _, R = self.step()
        self.assertEqual(R.report["errors"], [])
        self.assertIn("dirty", R.report["main_copies"]["summary"])

    def test_linked_worktree_resolves_to_its_main_copy_once(self):
        wt = self.tmp / "wt"
        self.g(self.copy, "worktree", "add", "-q", "-b", "side", str(wt))
        R = et.Run(self.argparse.Namespace(dry_run=False, machine="mini"))
        rows = et.main_copies_step(R, "dry", code_root=str(self.tmp / "code"), manifests=str(self.tmp / "manifests"),
                                   jobs=None, jobs_lib=str(GUARDIAN_JOBS_LIB), cwd_scan=(set(), True),
                                   known={"proj": [wt]})
        self.assertEqual([os.path.realpath(r["path"]) for r in rows], [os.path.realpath(str(self.copy))])
        self.assertEqual(rows[0]["state"], "would fast-forward", rows)
        self.assertEqual(rows[0]["name"], "proj", rows)  # the main copy's name, not the worktree's

    def test_linked_name_is_the_name_people_use(self):
        (self.tmp / "code" / "Pavilion").symlink_to(self.copy)
        R = et.Run(self.argparse.Namespace(dry_run=False, machine="mini"))
        rows = et.main_copies_step(R, "dry", code_root=str(self.tmp / "code"), manifests=str(self.tmp / "manifests"),
                                   jobs=None, jobs_lib=str(GUARDIAN_JOBS_LIB), cwd_scan=(set(), True), known={})
        self.assertEqual([r["name"] for r in rows], ["Pavilion"], rows)  # one row: the link and its target are one copy
        self.assertIn("would fast-forward: Pavilion", R.report["main_copies"]["summary"])

    def test_unreadable_copy_is_reported_not_dropped(self):
        broken = self.tmp / "code" / "broken"
        broken.mkdir()
        (broken / ".git").write_text("gitdir: %s\n" % (self.tmp / "nowhere"))
        R = et.Run(self.argparse.Namespace(dry_run=False, machine="mini"))
        rows = et.main_copies_step(R, "on", code_root=str(self.tmp / "code"), manifests=str(self.tmp / "manifests"),
                                   jobs=None, jobs_lib=str(GUARDIAN_JOBS_LIB), cwd_scan=(set(), True), known={})
        by = {os.path.basename(r["path"]): r for r in rows}
        self.assertEqual(by["broken"]["state"], "reported", rows)
        self.assertEqual(by["broken"]["reason"], "check failed", rows)
        self.assertEqual(by["proj"]["state"], "fast-forwarded", rows)

    def test_other_machines_do_nothing(self):
        R = et.Run(self.argparse.Namespace(dry_run=False, machine="macbook"))
        rows = et.main_copies_step(R, "on", code_root=str(self.tmp / "code"), manifests=str(self.tmp / "manifests"),
                                   jobs=None, jobs_lib=str(GUARDIAN_JOBS_LIB), cwd_scan=(set(), True), known={})
        self.assertEqual(rows, [])
        self.assertEqual(self.head(), self.start_head)

    def test_board_line_is_replaced_in_place(self):
        jobs = self.tmp / "jobs.json"
        jobs.write_text('{"jobs": [{"id": "%s", "note": "found it", "status": "todo"}]}' % et.MAIN_CARD)
        (self.copy / "a.txt").write_text("local edit\n")
        self.step(jobs=str(jobs))
        self.step(jobs=str(jobs))
        import json
        note = json.loads(jobs.read_text())["jobs"][0]["note"]
        self.assertTrue(note.startswith("found it | "), note)
        self.assertEqual(note.count(et.BOARD_MARK), 1, note)
        self.assertIn("dirty: proj", note)

    def test_dry_mode_writes_no_board_line(self):
        jobs = self.tmp / "jobs.json"
        body = '{"jobs": [{"id": "%s", "note": "found it", "status": "todo"}]}' % et.MAIN_CARD
        jobs.write_text(body)
        self.step(mode="dry", jobs=str(jobs))
        self.assertEqual(jobs.read_text(), body)


class MainCopyStandalone(MainCopyBase):
    """--main-copies-only: this step alone, in minutes, without the full pass's lock, pause flag or ledger."""

    def kw(self, **extra):
        kw = dict(code_root=str(self.tmp / "code"), manifests=str(self.tmp / "manifests"), jobs=None,
                  jobs_lib=str(GUARDIAN_JOBS_LIB), cwd_scan=(set(), True), known={})
        kw.update(extra)
        return kw

    def only(self, *argv, **extra):
        a = et.build_parser().parse_args(["--machine", "mini", "--main-copies-only"] + list(argv))
        R = et.Run(a)
        return et.main_copies_only(R, a, **self.kw(**extra)), R

    def hold(self, name):
        import fcntl
        state = self.tmp / "state"
        state.mkdir(exist_ok=True)
        f = open(str(state / name), "w")
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f

    def test_runs_only_this_step(self):
        rc, R = self.only("--main-copies", "on")
        self.assertEqual(rc, 0, R.report["errors"])
        self.assertEqual(self.head(), self.remote_head)
        state = self.tmp / "state"
        self.assertEqual(sorted(p.name for p in state.iterdir()),
                         ["main-copies-mini.json", "main-copies.lock", "main-copies.log"])
        import json
        rep = json.loads((state / "main-copies-mini.json").read_text())
        self.assertEqual([r["state"] for r in rep["main_copies"]["copies"]], ["fast-forwarded"])
        self.assertIn("minutes", rep)

    def test_global_dry_run_only_reports(self):
        rc, R = self.only("--main-copies", "on", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertEqual(self.head(), self.start_head)
        self.assertTrue((self.tmp / "state" / "main-copies-mini-dryrun.json").exists())
        self.assertEqual(R.report["main_copies"]["copies"][0]["state"], "would fast-forward")

    def test_off_unless_switched(self):
        rc, R = self.only()
        self.assertEqual(rc, 0)
        self.assertEqual(self.head(), self.start_head)
        self.assertEqual(R.report["main_copies"]["mode"], "off")

    def test_held_tidy_lock_does_not_block_it(self):
        self.hold("lock")                      # a full pass that has been running for hours
        rc, R = self.only("--main-copies", "dry")
        self.assertEqual(rc, 0)
        self.assertEqual(R.report["main_copies"]["copies"][0]["state"], "would fast-forward")

    def test_second_catch_up_changes_nothing(self):
        self.hold("main-copies.lock")
        rc, R = self.only("--main-copies", "on")
        self.assertEqual(rc, 0)
        self.assertEqual(self.head(), self.start_head)
        self.assertIn("another main-copy catch-up is running", R.report["main_copies"]["note"])

    def test_full_pass_step_shares_the_lock(self):
        self.hold("main-copies.lock")
        R = et.Run(self.argparse.Namespace(dry_run=False, machine="mini"))
        et.mains_step(R, "on", **self.kw())
        self.assertEqual(self.head(), self.start_head)
        self.assertIn("another main-copy catch-up is running", R.report["main_copies"]["note"])

    def test_time_budget_reports_unchecked_copies(self):
        self.g(self.copy, "pull", "-q", "--ff-only")     # level: still must not read as level when unchecked
        level = self.head()
        rc, R = self.only("--main-copies", "on", budget_s=0)
        row = R.report["main_copies"]["copies"][0]
        self.assertEqual((row["state"], row["reason"]), ("reported", "time budget used"), row)
        self.assertIsNone(row["behind"])
        self.assertEqual(self.head(), level)

    def test_main_wiring(self):
        # main() cannot run here without the real Mini paths, so its two wiring rules are pinned in its source:
        # the standalone run returns before the full pass's lock, and the full pass goes through the shared lock.
        import inspect
        src = inspect.getsource(et.main)
        self.assertLess(src.index("return main_copies_only(R, a)"), src.index("acquire_lock(R)"))
        self.assertIn("mains_step(R, a.main_copies", src)
        self.assertNotIn("main_copies_step(", src)

    def test_budget_flag_default_is_minutes(self):
        self.assertEqual(et.build_parser().parse_args([]).main_copies_budget, 15)

    def test_rows_carry_seconds(self):
        row, _R = self.step(mode="dry")
        self.assertIsInstance(row["seconds"], float)


class MainCopyMode(unittest.TestCase):
    def test_off_unless_switched(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(et.resolve_main_mode(None, Path(d))[0], "off")
            for bad in ("ON\n", "on \n", "on\non\n", "yes\n", ""):
                (Path(d) / "main-copies-mode").write_text(bad)
                self.assertEqual(et.resolve_main_mode(None, Path(d))[0], "off", repr(bad))
            (Path(d) / "main-copies-mode").write_text("dry\n")
            self.assertEqual(et.resolve_main_mode(None, Path(d))[0], "dry")
            self.assertEqual(et.resolve_main_mode("off", Path(d))[0], "off")  # the flag wins over the file

    def test_flag_default_is_unset(self):
        ap_default = et.build_parser().parse_args([]).main_copies
        self.assertIsNone(ap_default)


class MainCopyStatic(unittest.TestCase):
    FORBIDDEN = ('"reset"', '"stash"', '"rebase"', '"checkout"', '"switch"', '"clean"', '"push"', '"-D"',
                 '"--delete"', '"rm"', '"remove"', '"restore"', "unlink(", "rmtree", "os.remove")

    def test_no_destructive_git_verbs(self):
        import inspect
        fns = [f for n, f in vars(et).items() if callable(f) and ("main_cop" in n or n in ("carve_outs", "live_cwds"))]
        self.assertGreaterEqual(len(fns), 3, "main-copy functions not found")
        src = "\n".join(inspect.getsource(f) for f in fns)
        for word in self.FORBIDDEN:
            self.assertNotIn(word, src)
        self.assertIn('"--ff-only"', src)
        self.assertIn('"--no-overwrite-ignore"', src)


if __name__ == "__main__":
    unittest.main(verbosity=1)
