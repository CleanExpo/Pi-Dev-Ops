"""move_worktrees.py must never move a worktree that is dirty, recently touched or has an
active Done contract, and must leave the lock released. The control: a naive mover (set
MOVER=/path/to/naive.py) must FAIL these tests, proving they can fail.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REAL = Path(__file__).resolve().parent.parent / "move_worktrees.py"
MOVER = Path(os.environ.get("MOVER", REAL))
OLD = time.time() - 3 * 86400


def sh(*a, cwd=None):
    r = subprocess.run(list(a), cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, (a, r.stderr)
    return r.stdout


def age(root):
    for dp, _, fns in os.walk(root):
        if ".git" in Path(dp).parts and Path(dp).name != ".git":
            pass
        for f in fns:
            p = os.path.join(dp, f)
            if not os.path.islink(p):
                os.utime(p, (OLD, OLD))


class Mover(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.main, self.target, self.wts = base / "main", base / "ssd", base / "wts"
        for d in (self.main, self.target, self.wts):
            d.mkdir()
        g = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
        sh(*g, "init", "-q", "-b", "main", cwd=self.main)
        (self.main / "a.txt").write_text("a")
        sh(*g, "add", ".", cwd=self.main)
        sh(*g, "commit", "-qm", "init", cwd=self.main)
        self.g = g

    def tearDown(self):
        self.tmp.cleanup()

    def wt(self, name, aged=True):
        p = self.wts / name
        sh(*self.g, "worktree", "add", "-q", "-b", name, str(p), cwd=self.main)
        if aged:
            age(p)
        return p

    def mv(self, *wts, apply=True):
        args = [sys.executable, str(MOVER), "--target", str(self.target)] + (["--apply"] if apply else []) + [str(w) for w in wts]
        return subprocess.run(args, capture_output=True, text=True).stdout

    def test_clean_idle_worktree_moves_and_symlinks_and_unlocks(self):
        w = self.wt("clean")
        out = self.mv(w)
        self.assertIn("MOVED", out)
        self.assertTrue(w.is_symlink())
        self.assertTrue((self.target / "clean" / "a.txt").exists())
        self.assertEqual(sh("git", "status", "--porcelain", cwd=w), "")  # git still works through the link
        self.assertNotIn("locked", sh("git", "worktree", "list", "--porcelain", cwd=self.main))

    def test_uncommitted_change_is_never_moved(self):
        w = self.wt("dirty")
        (w / "a.txt").write_text("edited mid-build")
        age(w)  # old mtime: only the uncommitted check can catch it
        out = self.mv(w)
        self.assertIn("SKIP", out)
        self.assertIn("uncommitted", out)
        self.assertFalse(w.is_symlink())
        self.assertEqual((w / "a.txt").read_text(), "edited mid-build")
        self.assertFalse((self.target / "dirty").exists())

    def test_recent_file_is_never_moved(self):
        w = self.wt("fresh", aged=False)
        out = self.mv(w)
        self.assertIn("modified in the last 24h", out)
        self.assertFalse(w.is_symlink())

    def test_active_done_contract_is_never_moved(self):
        w = self.wt("active")
        d = w / ".claude" / "done"
        d.mkdir(parents=True)
        (d / "ACTIVE.json").write_text("{}")
        sh(*self.g, "add", "-f", ".", cwd=w)
        sh(*self.g, "commit", "-qm", "contract", cwd=w)
        age(w)
        out = self.mv(w)
        self.assertIn("ACTIVE.json", out)
        self.assertFalse(w.is_symlink())

    def load(self):
        spec = importlib.util.spec_from_file_location("mover_under_test", MOVER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_equal_length_corrupt_copy_never_replaces_the_original(self):
        w = self.wt("corrupt")
        (w / "b.txt").write_text("ORIGINAL")
        sh(*self.g, "add", ".", cwd=w)
        sh(*self.g, "commit", "-qm", "b", cwd=w)
        age(w)
        mod = self.load()
        real = shutil.copytree

        def bad_copy(src, dst, **kw):
            r = real(src, dst, **kw)
            Path(dst, "b.txt").write_text("CORRUPT!")  # same length as ORIGINAL
            return r

        shutil.copytree = bad_copy
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            shutil.copytree = real
        self.assertEqual(verdict, "SKIP")
        self.assertFalse(w.is_symlink())
        self.assertEqual((w / "b.txt").read_text(), "ORIGINAL")
        self.assertTrue((self.target / "corrupt").exists())  # bad copy is left for a human, not deleted

    def test_symlink_failure_restores_the_original_path(self):
        w = self.wt("nolink")
        mod = self.load()
        real = os.symlink

        def boom(*a, **k):
            raise OSError("injected")

        os.symlink = boom
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            os.symlink = real
        self.assertEqual(verdict, "SKIP")
        self.assertTrue(w.is_dir() and not w.is_symlink())
        self.assertTrue((w / "a.txt").exists())
        self.assertEqual(sh("git", "status", "--porcelain", cwd=w), "")
        self.assertNotIn("locked", sh("git", "worktree", "list", "--porcelain", cwd=self.main))
        self.assertEqual([p.name for p in self.wts.iterdir()], ["nolink"])  # no .moved- litter
        self.assertTrue((self.target / "nolink" / "a.txt").exists())  # verified copy left, not deleted

    def test_symlink_failure_never_deletes_a_replacement_destination(self):
        w = self.wt("swap")
        mod = self.load()
        real = os.symlink

        def swap_then_fail(src, dst, *a, **k):
            d = Path(src)
            d.rename(d.with_name("swap-aside"))
            d.mkdir()
            (d / "FOREIGN.txt").write_text("not ours")
            raise OSError("injected")

        os.symlink = swap_then_fail
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            os.symlink = real
        self.assertEqual(verdict, "SKIP")
        self.assertEqual((self.target / "swap" / "FOREIGN.txt").read_text(), "not ours")
        self.assertTrue((w / "a.txt").exists())

    def test_the_mover_never_deletes_anything(self):
        src = MOVER.read_text()
        calls = re.findall(r"\b(?:rmtree|rmdir|unlink|remove|removedirs|trash)\s*\(", src)
        self.assertEqual(calls, [])

    def test_the_original_is_kept_aside_and_its_path_is_printed(self):
        w = self.wt("keep")
        out = self.mv(w)
        self.assertIn("MOVED", out)
        asides = [p for p in self.wts.iterdir() if ".moved-" in p.name]
        self.assertEqual(len(asides), 1)
        self.assertRegex(asides[0].name, r"^keep\.moved-\d{8}T\d{6}Z-\d+$")
        self.assertIn(str(asides[0]), out)
        self.assertEqual((asides[0] / "a.txt").read_text(), "a")

    def test_an_empty_destination_created_at_claim_time_is_never_replaced(self):
        w = self.wt("claim")
        mod = self.load()
        real = os.mkdir
        seen = {}

        def racing_mkdir(path, *a, **k):
            if Path(path) == self.target / "claim":
                real(path)  # another process creates the name first, as an empty directory
                seen["ino"] = os.stat(path).st_ino
            return real(path, *a, **k)

        os.mkdir = racing_mkdir
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            os.mkdir = real
        self.assertEqual(verdict, "SKIP")
        self.assertEqual(os.stat(self.target / "claim").st_ino, seen["ino"])
        self.assertFalse(w.is_symlink())
        self.assertTrue((w / "a.txt").exists())

    def test_a_write_after_verification_is_never_lost(self):
        w = self.wt("late")
        mod = self.load()
        real = os.rename

        def late_write(src, dst, *a, **k):
            if Path(src) == w:
                (w / "a.txt").write_text("NEW DATA ARRIVED AFTER VERIFICATION")
            return real(src, dst, *a, **k)

        os.rename = late_write
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            os.rename = real
        self.assertEqual(verdict, "SKIP")
        self.assertFalse(w.is_symlink())
        self.assertEqual((w / "a.txt").read_text(), "NEW DATA ARRIVED AFTER VERIFICATION")
        self.assertEqual([p.name for p in self.wts.iterdir()], ["late"])

    def test_copy_failure_leaves_the_partial_copy_and_touches_nothing_else(self):
        w = self.wt("failcopy")
        mod = self.load()
        real = shutil.copytree

        def failing(src, dst, **kw):
            real(src, dst, **kw)
            raise OSError("injected")

        shutil.copytree = failing
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            shutil.copytree = real
        self.assertEqual(verdict, "SKIP")
        self.assertEqual([p.name for p in self.target.iterdir()], ["failcopy"])  # partial copy left, reported
        self.assertTrue((w / "a.txt").exists())

    def test_restore_failure_is_reported_with_a_nonzero_exit(self):
        w = self.wt("stranded")
        mod = self.load()
        real_symlink, real_rename = os.symlink, os.rename

        def boom(*a, **k):
            raise OSError("injected")

        def rename_unless_restore(src, dst, *a, **k):
            if ".moved-" in str(src) and Path(dst) == w:
                raise OSError("injected restore failure")
            return real_rename(src, dst, *a, **k)

        os.symlink, os.rename = boom, rename_unless_restore
        try:
            code = mod.main(["--target", str(self.target), "--apply", str(w)])
        finally:
            os.symlink, os.rename = real_symlink, real_rename
        self.assertEqual(code, 1)
        self.assertEqual(len([p for p in self.wts.iterdir() if ".moved-" in p.name]), 1)

    def test_a_destination_replaced_after_the_claim_is_never_deleted(self):
        w = self.wt("replaced")
        mod = self.load()
        real = os.mkdir

        def claim_then_swap(path, *a, **k):
            real(path, *a, **k)
            if Path(path) == self.target / "replaced":
                Path(path).rename(Path(path).with_name("replaced-aside"))
                real(path)
                (Path(path) / "FOREIGN.txt").write_text("not ours")

        os.mkdir = claim_then_swap
        try:
            verdict, _ = mod.move_one(w, self.target, True, time.time())
        finally:
            os.mkdir = real
        self.assertEqual(verdict, "SKIP")
        self.assertEqual((self.target / "replaced" / "FOREIGN.txt").read_text(), "not ours")
        self.assertFalse(w.is_symlink())

    def test_a_read_failure_after_the_rename_restores_the_original(self):
        w = self.wt("readfault")
        mod = self.load()
        real = mod.listing
        calls = {"n": 0}

        def flaky(root):
            calls["n"] += 1
            if calls["n"] == 3:  # the first read of the renamed-aside original
                raise OSError("injected read failure")
            return real(root)

        mod.listing = flaky
        verdict, msg = mod.move_one(w, self.target, True, time.time())
        self.assertEqual(verdict, "SKIP", msg)
        self.assertTrue(w.is_dir() and not w.is_symlink())
        self.assertTrue((w / "a.txt").exists())
        self.assertEqual([p.name for p in self.wts.iterdir()], ["readfault"])

    def test_a_read_failure_with_a_failed_restore_names_the_stranded_path(self):
        w = self.wt("readfault2")
        mod = self.load()
        real_listing, real_rename = mod.listing, os.rename
        calls = {"n": 0}

        def flaky(root):
            calls["n"] += 1
            if calls["n"] == 3:
                raise OSError("injected read failure")
            return real_listing(root)

        def no_restore(src, dst, *a, **k):
            if ".moved-" in str(src):
                raise OSError("injected restore failure")
            return real_rename(src, dst, *a, **k)

        mod.listing = flaky
        os.rename = no_restore
        try:
            verdict, msg = mod.move_one(w, self.target, True, time.time())
        finally:
            os.rename = real_rename
        self.assertEqual(verdict, "ERROR")
        aside = [p for p in self.wts.iterdir() if ".moved-" in p.name]
        self.assertEqual(len(aside), 1)
        self.assertIn(str(aside[0]), msg)

    def test_dry_run_moves_nothing(self):
        w = self.wt("dry")
        self.assertIn("WOULD-MOVE", self.mv(w, apply=False))
        self.assertFalse(w.is_symlink())


if __name__ == "__main__":
    unittest.main()
