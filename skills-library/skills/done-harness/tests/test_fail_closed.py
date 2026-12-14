"""UNI-2667: the Done gate must fail closed in Unite-Group-owned repositories.

Founder decision, 20/11/2026: a missing Done tree, contract, receipt or review is never
permission to proceed. Before this change preflight returned ALLOW with "no .claude/done
tree in this repo ... gates nothing", and selftest stayed 7/7 because it never built a
repository without a tree.

Run:  python skills/done-harness/tests/test_fail_closed.py   (exit 1 on any failure)
  or: python -m pytest skills/done-harness/tests/test_fail_closed.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
DONECTL = os.path.join(SCRIPTS, "donectl.py")
GATEHOUSE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "gatehouse", "scripts")
sys.path.insert(0, SCRIPTS)
import donectl  # noqa: E402

ESTATE = "https://github.com/CleanExpo/fixture-repo.git"
ESTATE_SSH = "git@github.com:CleanExpo/fixture-repo.git"
FOREIGN = "https://github.com/octocat/hello-world.git"


def sh(cmd, cwd=None, env=None, inp=None):
    return subprocess.run(cmd, cwd=cwd, env=env, input=inp, capture_output=True, text=True)


def make_repo(remote=None):
    d = tempfile.mkdtemp(prefix="done-failclosed-")
    for c in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "t@t"],
              ["git", "config", "user.name", "t"], ["git", "config", "core.autocrlf", "false"]):
        sh(c, d)
    with open(os.path.join(d, "a.txt"), "w", newline="\n") as f:
        f.write("a\n")
    sh(["git", "add", "-A"], d)
    sh(["git", "commit", "-q", "-m", "init"], d)
    if remote:
        sh(["git", "remote", "add", "origin", remote], d)
    return d


def decide(tool, payload, repo):
    return donectl.preflight(tool, payload, repo)["decision"]


class FailClosedDoneGate(unittest.TestCase):
    def setUp(self):
        self.made = []
        # The bootstrap audit log lands in this throwaway home, never the real one.
        self.home = tempfile.mkdtemp(prefix="done-home-")
        self.made.append(self.home)
        self.env = dict(os.environ, HOME=self.home, USERPROFILE=self.home)
        self._old = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
        os.environ["HOME"] = os.environ["USERPROFILE"] = self.home

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for d in self.made:
            shutil.rmtree(d, ignore_errors=True)

    def repo(self, remote=ESTATE):
        d = make_repo(remote)
        self.made.append(d)
        return d

    # ------------------------------------------------------------- no tree at all
    def test_no_tree_edit_is_denied(self):
        r = self.repo()
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_no_tree_write_new_file_is_denied(self):
        r = self.repo()
        self.assertEqual(decide("Write", {"file_path": os.path.join(r, "src", "x.ts")}, r), "DENY")

    def test_no_tree_mutating_bash_is_denied(self):
        r = self.repo()
        self.assertEqual(decide("Bash", {"command": "git commit -m x"}, r), "DENY")

    def test_no_tree_ssh_remote_is_also_estate(self):
        r = self.repo(ESTATE_SSH)
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_no_tree_ssh_host_alias_is_also_estate(self):
        # Multi-account machines use ~/.ssh/config aliases; the owner, not the host, decides.
        for remote in ("git@github.com-work:CleanExpo/fixture-repo.git",
                       "ssh://git@github.com/cleanexpo/fixture-repo",
                       "https://github.com/CLEANEXPO/fixture-repo"):
            with self.subTest(remote=remote):
                r = self.repo(remote)
                self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_lookalike_owner_is_not_estate(self):
        r = self.repo("https://github.com/CleanExpo-fork/fixture-repo.git")
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "ALLOW")

    def test_no_tree_read_only_stays_available(self):
        r = self.repo()
        self.assertEqual(decide("Read", {"file_path": os.path.join(r, "a.txt")}, r), "ALLOW")
        self.assertEqual(decide("Grep", {}, r), "ALLOW")
        self.assertEqual(decide("Bash", {"command": "git status --porcelain"}, r), "ALLOW")

    def test_no_tree_hand_written_contract_file_is_denied(self):
        # Without an authorised bootstrap, a Write may not conjure the tree itself.
        r = self.repo()
        target = os.path.join(r, ".claude", "done", "ACTIVE.json")
        self.assertEqual(decide("Write", {"file_path": target}, r), "DENY")

    def test_remote_probe_failure_is_denied(self):
        r = self.repo()
        real = donectl.git

        def flaky(args, cwd=None):
            if args[:2] == ["config", "--get"]:
                return 124, "TimeoutExpired: simulated"
            return real(args, cwd)
        donectl.git = flaky
        try:
            self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")
        finally:
            donectl.git = real

    # ------------------------------------------------------------ scope boundary
    def test_foreign_repo_without_tree_is_out_of_scope(self):
        r = self.repo(FOREIGN)
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "ALLOW")

    def test_not_a_repo_is_out_of_scope(self):
        d = tempfile.mkdtemp(prefix="done-norepo-")
        self.made.append(d)
        self.assertEqual(decide("Write", {"file_path": os.path.join(d, "x.txt")}, d), "ALLOW")

    # -------------------------------------------------------- tree states, estate
    def test_empty_tree_is_denied(self):
        r = self.repo()
        os.makedirs(os.path.join(r, ".claude", "done"))
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def bootstrap(self, r):
        p = sh([sys.executable, DONECTL, "init", "--authorised-by", "UNI-2667 test"], r, self.env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_malformed_contract_is_denied(self):
        r = self.repo()
        self.bootstrap(r)
        out = json.loads(sh([sys.executable, DONECTL, "start", "fail-closed test"], r, self.env).stdout)
        with open(out["contract_path"], "w") as f:
            f.write("{not json")
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_draft_contract_is_denied(self):
        r = self.repo()
        self.bootstrap(r)
        sh([sys.executable, DONECTL, "start", "fail-closed test"], r, self.env)
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_valid_locked_contract_allows_work(self):
        r = self.repo()
        self.bootstrap(r)
        out = json.loads(sh([sys.executable, DONECTL, "start", "fail-closed test"], r, self.env).stdout)
        with open(out["contract_path"]) as f:
            c = json.load(f)
        c["criteria"] = [{"id": "C1", "text": "holds", "recipe": "true"}]
        with open(out["contract_path"], "w") as f:
            json.dump(c, f)
        lk = sh([sys.executable, DONECTL, "lock"], r, self.env)
        self.assertEqual(lk.returncode, 0, lk.stdout + lk.stderr)
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "ALLOW")

    # ---------------------------------------------------------------- bootstrap
    def test_authorised_bootstrap_creates_only_the_done_tree_and_is_audited(self):
        r = self.repo()
        before = set(sh(["git", "status", "--porcelain", "--untracked-files=all"], r).stdout.splitlines())
        self.assertEqual(decide("Bash", {"command": '"%s" "%s" init --authorised-by UNI-2667'
                                          % (sys.executable, DONECTL)}, r), "ALLOW")
        self.bootstrap(r)
        after = set(sh(["git", "status", "--porcelain", "--untracked-files=all"], r).stdout.splitlines())
        new = after - before
        self.assertTrue(new)
        self.assertTrue(all(".claude/done/" in ln.replace("\\", "/") for ln in new), new)
        log = os.path.join(self.home, ".claude", "state", "done-bootstrap.jsonl")
        with open(log, encoding="utf-8") as f:
            rows = [json.loads(ln) for ln in f if ln.strip()]
        self.assertEqual(rows[-1]["authorised_by"], "UNI-2667 test")
        self.assertEqual(rows[-1]["remote_origin"], ESTATE)
        self.assertEqual(len(rows[-1]["head"]), 40)
        # Bootstrap grants nothing: product edits are still denied afterwards.
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_unauthorised_bootstrap_is_refused_and_creates_nothing(self):
        r = self.repo()
        p = sh([sys.executable, DONECTL, "init"], r, self.env)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(r, ".claude", "done")))

    def test_blank_authorisation_is_refused(self):
        r = self.repo()
        p = sh([sys.executable, DONECTL, "init", "--authorised-by", "  "], r, self.env)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(r, ".claude", "done")))

    def test_bootstrap_chained_with_other_work_is_denied(self):
        r = self.repo()
        cmd = '"%s" "%s" init --authorised-by x && echo hi > src.ts' % (sys.executable, DONECTL)
        self.assertEqual(decide("Bash", {"command": cmd}, r), "DENY")

    def test_unbootstrapped_refusals_say_run_init_alone(self):
        # UNI-3915, 12/12/2026: a fresh worktree of a repo that COMMITS contract.json and
        # lock.json has a .claude/done folder but no BOOTSTRAP.json, so every Bash call is
        # refused. The refusal said "Run `donectl init ...`", the agent ran
        # `donectl init ... 2>&1 | tail -3`, and that was refused with the SAME text,
        # because only a donectl call with nothing else on the line is let through.
        # Several turns were lost. Each refusal that sends the agent to donectl must say
        # to run it alone. The decisions themselves must not move.
        fragments = ("alone", "no pipe", "redirect", "&&")
        r = self.repo()
        d = os.path.join(r, ".claude", "done")
        os.makedirs(d)
        for name in ("contract.json", "lock.json"):
            with open(os.path.join(d, name), "w", newline="\n") as f:
                f.write("{}\n")
        sh(["git", "add", "-A"], r)
        sh(["git", "commit", "-q", "-m", "tracked done tree"], r)
        self.assertFalse(os.path.exists(os.path.join(d, donectl.BOOTSTRAP_MARKER)))

        res = donectl.preflight("Bash", {"command": "true"}, r)
        self.assertEqual(res["decision"], "DENY")
        for frag in fragments:
            self.assertIn(frag, res["reason"], "unbootstrapped tree")

        base = '"%s" "%s" init --authorised-by x' % (sys.executable, DONECTL)
        self.assertEqual(decide("Bash", {"command": base}, r), "ALLOW")
        self.assertEqual(decide("Bash", {"command": base + " 2>&1 | tail -3"}, r), "DENY")
        self.assertEqual(decide("Bash", {"command": base + " > out.txt"}, r), "DENY")

        # Bootstrapped, but no contract yet: start/lock are the next commands.
        self.bootstrap(r)
        res = donectl.preflight("Bash", {"command": "true"}, r)
        self.assertEqual(res["decision"], "DENY")
        for frag in fragments:
            self.assertIn(frag, res["reason"], "no locked contract")

        r2 = self.repo()
        res = donectl.preflight("Bash", {"command": "true"}, r2)
        self.assertEqual(res["decision"], "DENY")
        for frag in fragments:
            self.assertIn(frag, res["reason"], "no tree")

    def test_bootstrap_path_traversal_is_denied(self):
        r = self.repo()
        self.bootstrap(r)
        target = os.path.join(r, ".claude", "done", "..", "..", "src", "x.ts")
        self.assertEqual(decide("Write", {"file_path": target}, r), "DENY")

    # ---------------------------------------------------------------- selftest
    def test_selftest_now_covers_the_missing_tree_case(self):
        out, rc = donectl.selftest()
        names = [c["name"] for c in out["checks"]]
        self.assertIn("estate repo with NO done tree: mutation must DENY", names)
        self.assertEqual(rc, 0, out)

    # ------------------------------------------- review round 1 (codex, 7dcf57f6)
    # Finding 1: `git remote set-url` rode the "git remote" prefix, then estate scope
    # read the NEW owner and allowed product edits. Same kind as the earlier leaks
    # (`find -delete`, `git branch -D`, `python-evil`): a prefix match plus a deny-list.
    # These pin the structural allow-list, in both directions.
    LEAKS = (
        ("Bash", "git remote set-url origin https://github.com/octocat/r.git"),
        ("Bash", "git remote add other https://github.com/octocat/r.git"),
        ("Bash", "git remote rename origin old"),
        ("Bash", "git remote remove origin"),
        ("Bash", "git config --get x --add remote.origin.url y"),
        ("Bash", "git branch new-branch"),
        ("Bash", "git branch --set-upstream-to=origin/main"),
        ("Bash", "git diff --output=x.txt"),
        ("Bash", "git log --output=x.txt"),
        ("Bash", "git ls-remote --upload-pack=touch origin"),
        ("Bash", "git -c core.pager=less log"),
        ("Bash", "uniq a.txt b.txt"),
        ("Bash", "sort -o b.txt a.txt"),
        ("Bash", "sed -n 'w b.txt' a.txt"),
        ("Bash", "awk 'BEGIN{system(\"id\")}'"),
        ("Bash", "rg --pre=sh x"),
        ("Bash", "find . -fls out.txt"),
        ("Bash", "file -C -m x"),
        ("PowerShell", "git status | Out-File x"),
        ("PowerShell", "ls (Remove-Item a.txt)"),
        # Review round 2 (codex, 07982dec): bash quoting rules applied to PowerShell, and
        # git options that run programs named in git config.
        ("PowerShell", "git status \\| Out-File x"),
        ("Bash", "git diff --textconv"),
        ("Bash", "git cat-file --filters HEAD:a.txt"),
        # Same kind, other grammar differences between the two shells.
        ("PowerShell", "git log x,--output=y"),
        ("PowerShell", "git log @a"),
        ("PowerShell", "git log --% --output=y"),
        ("Bash", "git log *"),
        ("Bash", "git log 'x' --output=y"),
        ("Bash", "C:/tmp/git status"),
        ("Bash", "./ls"),
    )
    STILL_READ_ONLY = (
        "git status --porcelain", "git log --oneline -5", "git diff HEAD~1",
        "git show HEAD", "git remote -v", "git remote get-url origin", "git branch",
        "git branch -a", "git branch --show-current", "git config --get remote.origin.url",
        "git rev-parse HEAD", "ls", "ls -la", "cat a.txt", "grep -n a a.txt",
        "find . -name x.py", "wc -l a.txt", "pwd", "git log --stat -n 3",
        "git diff --cached --name-only", "git status -sb", "head -5 a.txt",
    )

    def test_mutating_commands_are_not_read_only(self):
        r = self.repo()
        for tool, cmd in self.LEAKS:
            with self.subTest(cmd=cmd):
                self.assertEqual(decide(tool, {"command": cmd}, r), "DENY")

    def test_read_only_commands_stay_available(self):
        r = self.repo()
        for cmd in self.STILL_READ_ONLY:
            with self.subTest(cmd=cmd):
                self.assertEqual(decide("Bash", {"command": cmd}, r), "ALLOW")

    def test_remote_rewrite_cannot_reopen_the_gate(self):
        # The reviewer's exact sequence, end to end.
        r = self.repo()
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")
        self.assertEqual(decide("Bash", {"command": "git remote set-url origin "
                                                    "https://github.com/octocat/r.git"}, r),
                         "DENY")

    # Finding 2: init created the tree, then failed writing the audit row, and a later
    # init saw the tree and skipped the audit. A tree must never exist without its row.
    def test_audit_failure_creates_nothing_and_retry_is_audited(self):
        r = self.repo()
        log = os.path.join(self.home, ".claude", "state", "done-bootstrap.jsonl")
        os.makedirs(log)                        # a directory where the file must go
        p = sh([sys.executable, DONECTL, "init", "--authorised-by", "UNI-2667 test"], r, self.env)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertFalse(os.path.exists(os.path.join(r, ".claude", "done")), p.stdout)
        self.assertFalse(os.path.exists(os.path.join(r, ".claude")), "parent left behind")
        os.rmdir(log)
        self.bootstrap(r)
        with open(log, encoding="utf-8") as f:
            rows = [json.loads(ln) for ln in f if ln.strip()]
        self.assertEqual([x["event"] for x in rows], ["done-bootstrap"])
        self.assertTrue(os.path.isfile(os.path.join(r, ".claude", "done", "ACTIVE.json")))

    # Finding 3: with .claude linked outside the repository, init wrote the tree there.
    def link_claude_outside(self, r):
        outside = tempfile.mkdtemp(prefix="done-outside-")
        self.made.append(outside)
        link = os.path.join(r, ".claude")
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            if os.name != "nt":
                raise
            # No symlink privilege on this Windows account: a junction needs none.
            p = sh(["cmd", "/c", "mklink", "/J", link, outside])
            if p.returncode != 0:
                self.fail("could not create a symlink or junction: " + p.stdout + p.stderr)
        return outside

    def test_bootstrap_refuses_a_done_root_outside_the_repo(self):
        r = self.repo()
        outside = self.link_claude_outside(r)
        p = sh([sys.executable, DONECTL, "init", "--authorised-by", "UNI-2667 test"], r, self.env)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertEqual(os.listdir(outside), [])
        # A crash also leaves `outside` empty (the old code raised FileExistsError on
        # Windows), so the refusal must be the deliberate one, naming its cause.
        self.assertIn("outside the repository", json.loads(p.stdout).get("error", ""),
                      p.stdout + p.stderr)

    def test_writes_through_a_linked_done_root_are_denied(self):
        r = self.repo()
        outside = self.link_claude_outside(r)
        os.makedirs(os.path.join(outside, "done", "work"))   # a tree that lives elsewhere
        tgt = os.path.join(r, ".claude", "done", "work", "x.json")
        self.assertEqual(decide("Write", {"file_path": tgt}, r), "DENY")
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    # Review round 3 (codex, 9fa1a15e): a hand-made empty .claude/done let `init` fill the
    # tree with no authoriser and no audit row. A folder is not authority; the marker the
    # audited bootstrap writes is.
    def test_hand_made_tree_init_needs_authorisation(self):
        r = self.repo()
        os.makedirs(os.path.join(r, ".claude", "done"))
        p = sh([sys.executable, DONECTL, "init"], r, self.env)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertEqual(os.listdir(os.path.join(r, ".claude", "done")), [])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "state",
                                                     "done-bootstrap.jsonl")))

    def test_hand_made_tree_grants_no_writes(self):
        r = self.repo()
        os.makedirs(os.path.join(r, ".claude", "done", "work"))
        tgt = os.path.join(r, ".claude", "done", "work", "x.json")
        self.assertEqual(decide("Write", {"file_path": tgt}, r), "DENY")
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")

    def test_hand_made_tree_authorised_init_is_audited_and_marked(self):
        r = self.repo()
        os.makedirs(os.path.join(r, ".claude", "done"))
        self.bootstrap(r)
        marker = os.path.join(r, ".claude", "done", "BOOTSTRAP.json")
        with open(marker, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["authorised_by"], "UNI-2667 test")
        log = os.path.join(self.home, ".claude", "state", "done-bootstrap.jsonl")
        with open(log, encoding="utf-8") as f:
            self.assertEqual([json.loads(x)["event"] for x in f if x.strip()],
                             ["done-bootstrap"])

    # Review round 4 (codex, 8e1cefc0): the driver checked only the folder, so on a
    # hand-made tree start/criteria/lock/verify ran, and a verify recipe forged the marker.
    def test_driver_refuses_an_unmarked_estate_tree(self):
        r = self.repo()
        os.makedirs(os.path.join(r, ".claude", "done"))
        marker = os.path.join(r, ".claude", "done", "BOOTSTRAP.json")
        forge = "echo forged > .claude/done/BOOTSTRAP.json"
        for args in (["start", "forge"],
                     ["criteria", "put", "--id", "C1", "--text", "t", "--recipe", forge],
                     ["lock"], ["verify"]):
            with self.subTest(cmd=args[0]):
                p = sh([sys.executable, DONECTL] + args, r, self.env)
                self.assertNotEqual(p.returncode, 0, p.stdout)
                self.assertIn(".claude/done has no BOOTSTRAP.json", p.stdout + p.stderr)
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(os.listdir(os.path.join(r, ".claude", "done")), [])
        tgt = os.path.join(r, ".claude", "done", "work", "x.json")
        self.assertEqual(decide("Write", {"file_path": tgt}, r), "DENY")

    def test_marker_cannot_be_written_by_a_tool(self):
        r = self.repo()
        self.bootstrap(r)
        marker = os.path.join(r, ".claude", "done", "BOOTSTRAP.json")
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool):
                self.assertEqual(decide(tool, {"file_path": marker}, r), "DENY")

    def test_locked_contract_without_marker_is_denied(self):
        r = self.repo()
        self.bootstrap(r)
        sh([sys.executable, DONECTL, "start", "marker test"], r, self.env)
        sh([sys.executable, DONECTL, "criteria", "put", "--id", "C1", "--text", "t",
            "--recipe", "git status"], r, self.env)
        lk = sh([sys.executable, DONECTL, "lock"], r, self.env)
        self.assertEqual(lk.returncode, 0, lk.stdout + lk.stderr)
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "ALLOW")
        os.remove(os.path.join(r, ".claude", "done", "BOOTSTRAP.json"))
        self.assertEqual(decide("Edit", {"file_path": os.path.join(r, "a.txt")}, r), "DENY")


class ReleaseEvidenceControls(unittest.TestCase):
    """Receipt, review and retry controls the directive lists beside the Done gate.
    They live in Gatehouse; these cases pin that they refuse, with a real commit."""

    def setUp(self):
        self.r = make_repo(ESTATE)
        self.t = tempfile.mkdtemp(prefix="gh-ev-")
        self.base = sh(["git", "rev-parse", "HEAD"], self.r).stdout.strip()
        with open(os.path.join(self.r, "b.txt"), "w", newline="\n") as f:
            f.write("b\n")
        sh(["git", "add", "b.txt"], self.r)
        sh(["git", "commit", "-q", "-m", "change"], self.r)
        self.head = sh(["git", "rev-parse", "HEAD"], self.r).stdout.strip()

    def tearDown(self):
        shutil.rmtree(self.r, ignore_errors=True)
        shutil.rmtree(self.t, ignore_errors=True)

    def verify(self, rows, checks=("unit",)):
        p = os.path.join(self.t, "r.jsonl")
        with open(p, "w") as f:
            f.write("".join(json.dumps(x) + "\n" for x in rows))
        return sh([sys.executable, os.path.join(GATEHOUSE, "verify_evidence.py"), p, self.head, "0", *checks]).returncode

    def good(self, **kw):
        return dict({"check": "unit", "exit_code": 0, "sha": self.head, "dirty_files": 0}, **kw)

    def test_receipt_positive_control(self):
        self.assertEqual(self.verify([self.good()]), 0)

    def test_missing_receipt_is_refused(self):
        self.assertEqual(self.verify([self.good()], checks=("unit", "e2e")), 1)

    def test_wrong_sha_receipt_is_refused(self):
        self.assertEqual(self.verify([self.good(sha=self.base)]), 1)

    def review(self, **kw):
        rep = dict({"schema": 2, "head_sha": self.head, "base_sha": self.base, "verdict": "PASS",
                    "blocking_findings": [], "reviewer_agent": "codex", "implementation_agent": "claude",
                    "reviewer_session_id": "s1", "coverage": {"reviewed": ["b.txt"], "not_reviewed": []}}, **kw)
        p = os.path.join(self.t, "rep.json")
        with open(p, "w") as f:
            json.dump(rep, f)
        return sh([sys.executable, os.path.join(GATEHOUSE, "review_evidence_audit.py"),
                   "--repo", self.r, "--report", p, "--base", self.base]).returncode

    def test_review_positive_control(self):
        self.assertEqual(self.review(), 0)

    def test_builder_self_review_is_refused(self):
        self.assertEqual(self.review(reviewer_agent="Claude"), 2)

    def test_retry_above_limit_is_refused(self):
        run = os.path.join(self.t, "run")
        g = [sys.executable, os.path.join(GATEHOUSE, "gatehouse.py"), "--dir", run]
        sh(g + ["init", "--run-id", "T", "--ticket", "UNI-2667", "--goal", "t", "--unit", "U1", "u"])
        rcs = [sh(g + ["attempt", "U1"]).returncode for _ in range(4)]
        self.assertEqual(rcs, [0, 0, 0, 3])


if __name__ == "__main__":
    res = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if res.wasSuccessful() else 1)
