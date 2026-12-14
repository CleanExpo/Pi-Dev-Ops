#!/usr/bin/env python3
"""Handoff claims (UNI-3935): a second session is refused while a claim is fresh.

Every test uses a temporary folder; the real ~/session-handoffs is never touched.
The race tests start real operating-system processes that call acquire at the same
instant (a barrier releases them together), and repeat it RACE_ROUNDS times. A claim
that only checked "does the file exist" and then wrote would let two win; these fail it.
Plain unittest; exits 1 on any failure.
"""
import contextlib
import errno
import importlib.util
import io
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock as mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "handoff_claim.py"
RACE_ROUNDS = 60
TMP_DIR = ".handoff-claim-tmp"  # UNI-3942: the one folder whose files the tool owns
T0 = datetime(2026, 12, 13, 1, 0, 0, tzinfo=timezone.utc)

spec = importlib.util.spec_from_file_location("handoff_claim", SCRIPT)
hc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hc)


def _contender(handoff, session, now, barrier, out):
    barrier.wait()
    try:
        outcome, _ = hc.acquire(handoff, session, hostname="host-" + session, now=now)
    except hc.ClaimError as exc:
        outcome = "ERR%d" % exc.code
    out.put((session, outcome))


def race(handoff, sessions, now):
    ctx = multiprocessing.get_context("fork" if "fork" in multiprocessing.get_all_start_methods()
                                      else "spawn")
    barrier, out = ctx.Barrier(len(sessions)), ctx.Queue()
    procs = [ctx.Process(target=_contender, args=(handoff, s, now, barrier, out)) for s in sessions]
    for p in procs:
        p.start()
    results = [out.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=60)
    return dict(results)


class HandoffClaim(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="handoff-claim-"))
        self.handoff = self.dir / "handoff-1.md"
        self.handoff.write_text("# handoff\n", encoding="utf-8")
        self.sidecar = Path(str(self.handoff) + ".claim.json")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def cli(self, *args, session_env=""):
        # The real session's id must never leak into a test, so the variable is always set here.
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID")}
        env["CLAUDE_CODE_SESSION_ID"] = session_env
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                           timeout=60, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_expiry_outside_one_minute_to_seven_days_is_refused(self):
        for ttl in ("0", "-1", "59", str(7 * 24 * 3600 + 1), "1" + "0" * 50):
            with self.subTest(ttl=ttl):
                code, out = self.cli("acquire", str(self.handoff), "--ttl", ttl, session_env="A")
                self.assertEqual(code, 3, out)
                self.assertNotIn("Traceback", out)
                self.assertFalse(self.sidecar.exists())

    def test_every_command_refuses_a_linked_handoff(self):
        link = self.dir / "link.md"
        link.symlink_to(self.handoff)
        for cmd in ("acquire", "release", "status"):
            with self.subTest(cmd=cmd):
                code, out = self.cli(cmd, str(link), session_env="A")
                self.assertEqual(code, 3, out)
                self.assertIn("symbolic link", out)

    def test_status_changes_nothing_on_disk(self):
        before = sorted(p.name for p in self.dir.iterdir())
        code, out = self.cli("status", str(self.handoff))
        self.assertEqual((code, out.strip()), (0, "NO_CLAIM"))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), before)

    def test_cli_takes_the_session_id_claude_code_sets(self):
        # Claude Code sets CLAUDE_CODE_SESSION_ID; the skills run acquire/release without --session.
        code, out = self.cli("acquire", str(self.handoff), session_env="sess-real-1")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(self.sidecar.read_text())["session_id"], "sess-real-1")
        code, out = self.cli("acquire", str(self.handoff), session_env="sess-other-2")
        self.assertEqual(code, 2, out)
        self.assertIn("sess-real-1", out)
        code, out = self.cli("release", str(self.handoff), session_env="sess-real-1")
        self.assertEqual(code, 0, out)

    def test_unclaimed_handoff_gets_sidecar_with_three_fields(self):
        outcome, _ = hc.acquire(str(self.handoff), "A", hostname="mini", now=T0)
        self.assertEqual(outcome, "CLAIMED")
        data = json.loads(self.sidecar.read_text())
        self.assertEqual(data["session_id"], "A")
        self.assertEqual(data["hostname"], "mini")
        self.assertEqual(data["acquired_at"], "2026-12-13T01:00:00Z")
        self.assertEqual(data["expires_at"], "2026-12-13T03:00:00Z")

    def test_fresh_claim_refuses_another_session_and_names_holder(self):
        hc.acquire(str(self.handoff), "A", hostname="mini", now=T0)
        before = self.sidecar.read_text()
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(str(self.handoff), "B", hostname="pc", now=T0 + timedelta(minutes=119))
        self.assertEqual(ctx.exception.code, 2)
        for needle in ("A", "mini", "2026-12-13T03:00:00Z"):
            self.assertIn(needle, ctx.exception.message)
        self.assertEqual(self.sidecar.read_text(), before)

    def test_same_holder_renews_and_keeps_original_acquired_time(self):
        hc.acquire(str(self.handoff), "A", hostname="mini", now=T0)
        outcome, rec = hc.acquire(str(self.handoff), "A", hostname="mini", now=T0 + timedelta(hours=1))
        self.assertEqual(outcome, "RENEWED")
        data = json.loads(self.sidecar.read_text())
        self.assertEqual(data["acquired_at"], "2026-12-13T01:00:00Z")
        self.assertEqual(data["expires_at"], "2026-12-13T04:00:00Z")
        with self.assertRaises(hc.ClaimError):  # renewed claim still shuts B out at the old expiry
            hc.acquire(str(self.handoff), "B", hostname="pc", now=T0 + timedelta(hours=2, minutes=30))

    def test_expired_claim_is_taken_over(self):
        hc.acquire(str(self.handoff), "A", hostname="mini", now=T0)
        # UNI-3942: takeover now waits for expiry plus the clock-skew margin (hc.SKEW_SECONDS)
        outcome, rec = hc.acquire(str(self.handoff), "B", hostname="pc",
                                  now=T0 + timedelta(hours=2, seconds=hc.SKEW_SECONDS))
        self.assertEqual(outcome, "TOOK_OVER")
        data = json.loads(self.sidecar.read_text())
        self.assertEqual((data["session_id"], data["took_over_from"]), ("B", "A"))

    def test_other_session_cannot_release_and_claim_survives(self):
        hc.acquire(str(self.handoff), "A", hostname="mini", now=T0)
        before = self.sidecar.read_text()
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.release(str(self.handoff), "B", now=T0)  # fixed clock: release now checks skew
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.sidecar.read_text(), before)

    def test_holder_release_lets_another_session_acquire(self):
        hc.acquire(str(self.handoff), "A", hostname="mini", now=T0)
        self.assertEqual(hc.release(str(self.handoff), "A", now=T0)[0], "RELEASED")
        self.assertFalse(self.sidecar.exists())
        outcome, _ = hc.acquire(str(self.handoff), "B", hostname="pc", now=T0 + timedelta(minutes=1))
        self.assertEqual(outcome, "CLAIMED")

    def test_release_with_no_claim_is_harmless(self):
        self.assertEqual(hc.release(str(self.handoff), "A")[0], "NO_CLAIM")

    def test_malformed_sidecar_stops_and_is_never_overwritten(self):
        bad = ["{not json", "[]", json.dumps({"session_id": "A"}),
               json.dumps({"session_id": "A", "hostname": "h", "acquired_at": "yesterday",
                           "expires_at": "tomorrow"}), ""]
        for text in bad:
            self.sidecar.write_text(text)
            for call in (lambda: hc.acquire(str(self.handoff), "A", now=T0 + timedelta(days=9)),
                         lambda: hc.release(str(self.handoff), "A")):
                with self.assertRaises(hc.ClaimError) as ctx:
                    call()
                self.assertEqual(ctx.exception.code, 3)
                self.assertEqual(self.sidecar.read_text(), text)

    def test_missing_session_identity_is_refused(self):
        for session in ("", "   ", None):
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(str(self.handoff), session, now=T0)
            self.assertEqual(ctx.exception.code, 3)
        self.assertFalse(self.sidecar.exists())
        code, out = self.cli("acquire", str(self.handoff))
        self.assertEqual(code, 3, out)
        self.assertFalse(self.sidecar.exists())

    def test_symlinked_sidecar_or_handoff_is_refused(self):
        victim = self.dir / "victim.txt"
        victim.write_text("keep")
        os.symlink(victim, self.sidecar)
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(str(self.handoff), "A", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertEqual(victim.read_text(), "keep")
        link = self.dir / "link.md"
        os.symlink(self.handoff, link)
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(str(link), "A", now=T0)
        self.assertEqual(ctx.exception.code, 3)

    def test_missing_handoff_is_refused(self):
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(str(self.dir / "nope.md"), "A", now=T0)
        self.assertEqual(ctx.exception.code, 3)

    def test_command_line_exit_codes_and_messages(self):
        h = str(self.handoff)
        code, out = self.cli("acquire", h, "--session", "A")
        self.assertEqual(code, 0, out)
        self.assertIn("CLAIMED", out)
        code, out = self.cli("acquire", h, "--session", "B")
        self.assertEqual(code, 2, out)
        self.assertIn("session A", out)
        code, out = self.cli("status", h)
        self.assertEqual(code, 0, out)
        self.assertIn("session A", out)
        code, out = self.cli("release", h, "--session", "B")
        self.assertEqual(code, 2, out)
        code, out = self.cli("release", h, "--session", "A")
        self.assertEqual(code, 0, out)
        self.assertFalse(self.sidecar.exists())

    def test_race_on_unclaimed_handoff_exactly_one_wins(self):
        for i in range(RACE_ROUNDS):
            handoff = self.dir / f"race-{i}.md"
            handoff.write_text("x")
            results = race(str(handoff), ["A", "B", "C"], T0)
            wins = [s for s, o in results.items() if o == "CLAIMED"]
            self.assertEqual(len(wins), 1, f"round {i}: {results}")
            self.assertEqual(sorted(o for o in results.values() if o != "CLAIMED"), ["ERR2", "ERR2"],
                             f"round {i}: {results}")
            data = json.loads(Path(str(handoff) + ".claim.json").read_text())
            self.assertEqual(data["session_id"], wins[0], f"round {i}")

    def test_race_for_expired_claim_exactly_one_takes_over(self):
        for i in range(RACE_ROUNDS):
            handoff = self.dir / f"stale-{i}.md"
            handoff.write_text("x")
            hc.acquire(str(handoff), "OLD", hostname="old", now=T0)
            results = race(str(handoff), ["B", "C", "D"], T0 + timedelta(hours=3))
            wins = [s for s, o in results.items() if o == "TOOK_OVER"]
            self.assertEqual(len(wins), 1, f"round {i}: {results}")
            self.assertEqual(sorted(o for o in results.values() if o != "TOOK_OVER"), ["ERR2", "ERR2"],
                             f"round {i}: {results}")
            data = json.loads(Path(str(handoff) + ".claim.json").read_text())
            self.assertEqual(data["session_id"], wins[0], f"round {i}")


HOLDER_SCRIPT = (
    "import fcntl, os, sys\n"
    "fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    "print('held', flush=True)\n"
    "sys.stdin.readline()\n"
)


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class HandoffClaimFollowUps(unittest.TestCase):
    """UNI-3942: crash-safe create, filesystem errors, timestamp sanity, clock skew,
    expired-holder resurrection, lock isolation, platform message."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="handoff-claim-"))
        self.handoff = self.dir / "handoff-1.md"
        self.handoff.write_text("# handoff\n", encoding="utf-8")
        self.sidecar = Path(str(self.handoff) + ".claim.json")
        self.h = str(self.handoff)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def temps(self):
        # UNI-3942: temps live in the reserved folder; earlier in-folder forms are still
        # matched so a leftover of any form fails the "no temp left" assertions.
        found = [p.name for p in self.dir.iterdir()
                 if p.name.startswith(".claim-") or ".claim-tmp-" in p.name]
        reserved = self.dir / TMP_DIR
        if reserved.is_dir():
            found += [TMP_DIR + "/" + p.name for p in reserved.iterdir()]
        return sorted(found)

    def main(self, *argv, now=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = hc.main(list(argv), now=now)
        return code, err.getvalue()

    # A. crash-safe exclusive create
    def test_uni3942_collision_between_read_and_create_leaves_competitor_untouched(self):
        real_read = hc._read_claim
        competitor = b'{"competitor": true}\n'

        def read_then_compete(sidecar):
            result = real_read(sidecar)
            Path(sidecar).write_bytes(competitor)
            return result

        with mock.patch.object(hc, "_read_claim", read_then_compete):
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(self.h, "A", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("appeared while locked", ctx.exception.message)
        self.assertEqual(self.sidecar.read_bytes(), competitor)
        self.assertEqual(self.temps(), [])

    def test_uni3942_failure_before_link_leaves_no_sidecar_and_no_temp(self):
        for err in (OSError(errno.EPERM, "no links"), OSError(errno.ENOTSUP, "no links")):
            with self.subTest(err=err):
                with mock.patch.object(hc.os, "link", side_effect=err) as link:
                    with self.assertRaises(hc.ClaimError) as ctx:
                        hc.acquire(self.h, "A", now=T0)
                self.assertEqual(link.call_count, 1)  # UNI-3942: the injected failure ran
                self.assertEqual(ctx.exception.code, 3)
                self.assertIn("hard links", ctx.exception.message)
                self.assertFalse(self.sidecar.exists())
                self.assertEqual(self.temps(), [])

    def test_uni3942_crash_during_write_leaves_no_sidecar(self):
        with mock.patch.object(hc.os, "fsync", side_effect=OSError(errno.EIO, "disk")) as fsync:
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(self.h, "A", now=T0)
        self.assertEqual(fsync.call_count, 1)  # UNI-3942: the injected failure ran
        self.assertEqual(ctx.exception.code, 3)
        self.assertNotIn("Traceback", ctx.exception.message)
        self.assertIn("cannot write a claim", ctx.exception.message)
        self.assertIn("disk", ctx.exception.message)
        self.assertFalse(self.sidecar.exists())
        self.assertEqual(self.temps(), [])

    def test_uni3942_sidecar_is_complete_the_moment_it_exists(self):
        # If the create path is interrupted at any point, the sidecar either does not exist
        # or is the complete record: link publishes a finished file.
        seen = []
        real_link = hc.os.link

        def spy(src, dst, *a, **k):
            seen.append(json.loads(Path(src).read_text()))
            return real_link(src, dst, *a, **k)

        with mock.patch.object(hc.os, "link", spy):
            hc.acquire(self.h, "A", hostname="mini", now=T0)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0], json.loads(self.sidecar.read_text()))
        self.assertEqual(self.temps(), [])

    def test_uni3942_post_link_temp_cleanup_failure_does_not_fail_the_claim(self):
        real_unlink = hc.os.unlink
        refused = []

        def unlink(path, *a, **k):
            if (os.path.basename(os.path.dirname(str(path))) == TMP_DIR
                    and os.path.basename(str(path)).startswith("handoff-1.md.")):
                refused.append(str(path))
                raise OSError(errno.EACCES, "cannot remove temp")
            return real_unlink(path, *a, **k)

        with mock.patch.object(hc.os, "unlink", unlink):
            outcome, rec = hc.acquire(self.h, "A", hostname="mini", now=T0)
        self.assertEqual(len(refused), 1, refused)  # UNI-3942: the injected failure ran
        self.assertEqual(outcome, "CLAIMED")
        self.assertEqual(json.loads(self.sidecar.read_text()), rec)

    # B. filesystem errors
    def test_uni3942_replace_failure_is_exit_3_and_keeps_old_claim(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        before = self.sidecar.read_bytes()
        with mock.patch.object(hc.os, "replace", side_effect=OSError(errno.EIO, "disk")) as replace:
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(hours=1))
        self.assertEqual(replace.call_count, 1)  # UNI-3942: the injected failure ran
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("cannot replace", ctx.exception.message)
        self.assertEqual(self.sidecar.read_bytes(), before)
        self.assertEqual(self.temps(), [])

    def test_uni3942_release_unlink_failure_is_exit_3(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        real_unlink = hc.os.unlink

        calls = []

        def unlink(path, *a, **k):
            if str(path).endswith(".claim.json"):
                calls.append(str(path))
                raise OSError(errno.EACCES, "denied")
            return real_unlink(path, *a, **k)

        with mock.patch.object(hc.os, "unlink", unlink):
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.release(self.h, "A", now=T0)  # UNI-3942: fixed clock, so skew cannot answer first
        self.assertEqual(calls, [str(self.sidecar)])  # the injected failure ran
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("cannot remove", ctx.exception.message)
        self.assertIn("denied", ctx.exception.message)
        self.assertTrue(self.sidecar.exists())

    # C. timestamp sanity and encoding
    def malformed_cases(self):
        base = {"session_id": "A", "hostname": "h", "acquired_at": iso(T0),
                "expires_at": iso(T0 + timedelta(hours=2))}
        far = dict(base, expires_at="2099-01-01T00:00:00Z")
        backwards = dict(base, renewed_at=iso(T0 - timedelta(minutes=30)))
        short = dict(base, expires_at=iso(T0 + timedelta(seconds=30)))
        before_base = dict(base, expires_at=iso(T0 - timedelta(hours=1)))
        renewed_short = dict(base, renewed_at=iso(T0 + timedelta(minutes=10)),
                             expires_at=iso(T0 + timedelta(minutes=10, seconds=5)))
        bad_renewed = dict(base, renewed_at="soon")
        return {
            "year-2099 expiry": json.dumps(far).encode(),
            "renewed before acquired": json.dumps(backwards).encode(),
            "expiry under TTL_MIN": json.dumps(short).encode(),
            "expiry before acquisition": json.dumps(before_base).encode(),
            "expiry under TTL_MIN of renewal": json.dumps(renewed_short).encode(),
            "renewed_at unparseable": json.dumps(bad_renewed).encode(),
            "invalid utf-8": b"\xff\xfe{\"session_id\": \"A\"}",
        }

    def test_uni3942_insane_timestamps_and_bad_bytes_are_malformed_exit_3(self):
        now = T0 + timedelta(minutes=30)  # UNI-3942: injected via main(now=...), not --now
        for name, raw in self.malformed_cases().items():
            self.sidecar.write_bytes(raw)
            for argv in (("acquire", self.h, "--session", "B"),
                         ("acquire", self.h, "--session", "A"),
                         ("release", self.h, "--session", "A"),
                         ("status", self.h)):
                with self.subTest(case=name, cmd=argv[0]):
                    code, err = self.main(*argv, now=now)
                    self.assertEqual(code, 3, err)
                    self.assertNotIn("Traceback", err)
                    self.assertIn("delete", err)
                    self.assertIn("no session is still working", err)
                    self.assertEqual(self.sidecar.read_bytes(), raw)

    # D. clock skew
    def test_uni3942_claim_from_a_clock_over_300s_ahead_is_exit_3(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(seconds=301))
        before = self.sidecar.read_bytes()
        for fn in (lambda: hc.acquire(self.h, "B", now=T0),
                   lambda: hc.acquire(self.h, "A", now=T0),
                   lambda: hc.release(self.h, "A", now=T0)):
            with self.assertRaises(hc.ClaimError) as ctx:
                fn()
            self.assertEqual(ctx.exception.code, 3)
            self.assertIn("ahead", ctx.exception.message)
            self.assertIn("NTP", ctx.exception.message)
            self.assertEqual(self.sidecar.read_bytes(), before)

    def test_uni3942_claim_299s_ahead_is_accepted_as_fresh(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(seconds=299))
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "B", now=T0)
        self.assertEqual(ctx.exception.code, 2)

    def test_uni3942_takeover_waits_for_expiry_plus_skew_margin(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        expires = T0 + timedelta(hours=2)
        before = self.sidecar.read_bytes()
        for now in (expires, expires + timedelta(seconds=299)):
            with self.subTest(now=now):
                with self.assertRaises(hc.ClaimError) as ctx:
                    hc.acquire(self.h, "B", hostname="pc", now=now)
                self.assertEqual(ctx.exception.code, 2)
                self.assertEqual(self.sidecar.read_bytes(), before)
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "B", hostname="pc", now=expires + timedelta(seconds=1))
        self.assertIn("clock-skew margin", ctx.exception.message)
        outcome, _ = hc.acquire(self.h, "B", hostname="pc", now=expires + timedelta(seconds=300))
        self.assertEqual(outcome, "TOOK_OVER")

    def test_uni3942_status_reports_skew_without_changing_files(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(seconds=400))
        before = (self.sidecar.read_bytes(), sorted(p.name for p in self.dir.iterdir()))
        self.assertEqual(self.main("status", self.h, now=T0)[0], 0)  # UNI-3942: not --now
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            hc.main(["status", self.h], now=T0)
        self.assertIn("ahead", out.getvalue())
        self.assertEqual((self.sidecar.read_bytes(), sorted(p.name for p in self.dir.iterdir())), before)

    def test_uni3942_now_is_sampled_after_the_lock_is_taken(self):
        events = []
        real_lock = hc._open_lock

        def lock(path):
            events.append("lock")
            return real_lock(path)

        class SpyDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                events.append("now")
                return datetime.now(tz)

        with mock.patch.object(hc, "_open_lock", lock), mock.patch.object(hc, "datetime", SpyDatetime):
            hc.acquire(self.h, "A", hostname="mini")
        self.assertEqual(events[:2], ["lock", "now"])
        events.clear()
        with mock.patch.object(hc, "_open_lock", lock), mock.patch.object(hc, "datetime", SpyDatetime):
            hc.release(self.h, "A")
        self.assertEqual(events[:2], ["lock", "now"])

    # E. expired holder
    def test_uni3942_expired_holder_acquires_afresh_not_renews(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        later = T0 + timedelta(hours=2, seconds=1)
        outcome, rec = hc.acquire(self.h, "A", hostname="mini", now=later)
        self.assertEqual(outcome, "CLAIMED")
        data = json.loads(self.sidecar.read_text())
        self.assertEqual(data["acquired_at"], iso(later))
        self.assertNotIn("renewed_at", data)
        self.assertEqual(data["expires_at"], iso(later + timedelta(hours=2)))

    def test_uni3942_unexpired_holder_still_renews_keeping_acquired_at(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        outcome, _ = hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(hours=2, seconds=-1))
        self.assertEqual(outcome, "RENEWED")
        self.assertEqual(json.loads(self.sidecar.read_text())["acquired_at"], iso(T0))

    # lock isolation, deterministic
    def test_uni3942_lock_held_by_another_process_blocks_acquire(self):
        lock_path = str(self.handoff) + ".claim.lock"
        holder = subprocess.Popen([sys.executable, "-c", HOLDER_SCRIPT, lock_path],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            with mock.patch.object(hc, "LOCK_WAIT_SECONDS", 0.5):
                with self.assertRaises(hc.ClaimError) as ctx:
                    hc.acquire(self.h, "A", now=T0)
            self.assertEqual(ctx.exception.code, 3)
            self.assertIn("busy", ctx.exception.message)
            self.assertFalse(self.sidecar.exists())
            self.assertEqual(self.temps(), [])
        finally:
            holder.stdin.close()
            holder.wait(timeout=30)
            holder.stdout.close()
        outcome, _ = hc.acquire(self.h, "A", now=T0)
        self.assertEqual(outcome, "CLAIMED")

    # renew/release versus takeover, both orders
    def test_uni3942_takeover_first_then_old_holder_acquire_or_release_is_refused(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        hc.acquire(self.h, "B", hostname="pc", now=T0 + timedelta(hours=3))
        successor = self.sidecar.read_bytes()
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(hours=3, seconds=5))
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.sidecar.read_bytes(), successor)
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.release(self.h, "A", now=T0 + timedelta(hours=3, seconds=6))
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.sidecar.read_bytes(), successor)

    def test_uni3942_renew_first_then_takeover_is_refused(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(hours=1, minutes=59))
        renewed = self.sidecar.read_bytes()
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "B", hostname="pc", now=T0 + timedelta(hours=3))
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.sidecar.read_bytes(), renewed)

    # F. platform
    def test_uni3942_missing_fcntl_names_the_supported_platforms(self):
        with mock.patch.object(hc, "fcntl", None):
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(self.h, "A", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("macOS or Linux", ctx.exception.message)
        self.assertFalse(self.sidecar.exists())


def _crash_at_link(handoff, when):
    """Child process: acquire as A, dying with os._exit just before or just after os.link."""
    real_link = os.link

    def link(src, dst, *a, **k):
        if when == "before":
            os._exit(0)
        real_link(src, dst, *a, **k)
        os._exit(0)

    with mock.patch.object(hc.os, "link", link):
        hc.acquire(handoff, "A", hostname="mini")
    os._exit(1)  # the hook never ran: the parent sees exit 1


def run_crash_child(handoff, when):
    ctx = multiprocessing.get_context("fork" if "fork" in multiprocessing.get_all_start_methods()
                                      else "spawn")
    p = ctx.Process(target=_crash_at_link, args=(handoff, when))
    p.start()
    p.join(timeout=60)
    return p.exitcode


class HandoffClaimRound2(unittest.TestCase):
    """UNI-3942 round 2: the writer cannot publish what its reader rejects, one handoff has
    one identity, no caller-supplied clock on the command line, lock errors are classified,
    the crash boundary is tested and leftover temps are collected."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="handoff-claim-"))
        self.handoff = self.dir / "handoff-1.md"
        self.handoff.write_text("# handoff\n", encoding="utf-8")
        self.sidecar = Path(str(self.handoff) + ".claim.json")
        self.h = str(self.handoff)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def cli(self, *args, session_env=""):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID")}
        env["CLAUDE_CODE_SESSION_ID"] = session_env
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                           timeout=60, env=env)
        return r.returncode, r.stdout + r.stderr

    def listing(self):
        return sorted(p.name for p in self.dir.iterdir())

    def assert_readable(self):
        """Class oracle: whatever the writer published, the reader accepts."""
        claim = hc.status(self.h)
        self.assertIsNotNone(claim)
        return claim

    # 1. writer publishes a record its own reader rejects
    def test_uni3942_renew_with_clock_stepped_back_stays_readable(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        outcome, rec = hc.acquire(self.h, "A", hostname="mini", now=T0 - timedelta(seconds=60))
        self.assertEqual(outcome, "RENEWED")
        claim = self.assert_readable()
        self.assertEqual(claim["acquired_at"], iso(T0))
        self.assertGreaterEqual(claim.get("renewed_at", claim["acquired_at"]), claim["acquired_at"])
        self.assertEqual(claim["expires_at"], iso(T0 + timedelta(hours=2)))
        self.assertEqual(hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(minutes=5))[0],
                         "RENEWED")
        self.assertEqual(hc.release(self.h, "A", now=T0 + timedelta(minutes=6))[0], "RELEASED")

    def test_uni3942_renew_keeps_a_later_renewal_base(self):
        # A renewal written up to the skew margin ahead is never moved backwards.
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(minutes=10))
        hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(minutes=8))
        claim = self.assert_readable()
        self.assertEqual(claim["renewed_at"], iso(T0 + timedelta(minutes=10)))
        self.assertEqual(claim["expires_at"], iso(T0 + timedelta(hours=2, minutes=10)))

    def test_uni3942_empty_hostname_falls_back_and_stays_readable(self):
        with mock.patch.object(hc.socket, "gethostname", return_value="") as gh:
            outcome, rec = hc.acquire(self.h, "A", now=T0)
        self.assertEqual(gh.call_count, 1)
        self.assertEqual(outcome, "CLAIMED")
        self.assertEqual(rec["hostname"], "unknown-host")
        self.assertEqual(self.assert_readable()["hostname"], "unknown-host")

    def test_uni3942_non_utc_aware_now_is_normalised_to_utc(self):
        for offset in (-1, 1, 10):
            with self.subTest(offset=offset):
                local = T0.astimezone(timezone(timedelta(hours=offset)))
                outcome, rec = hc.acquire(self.h, "A", hostname="mini", now=local)
                self.assertEqual(outcome, "CLAIMED")
                self.assertEqual(rec["acquired_at"], iso(T0))
                self.assertEqual(rec["expires_at"], iso(T0 + timedelta(hours=2)))
                self.assert_readable()
                self.assertEqual(hc.release(self.h, "A", now=T0)[0], "RELEASED")

    def test_uni3942_naive_now_is_refused_and_nothing_written(self):
        naive = datetime(2026, 12, 13, 1, 0, 0)
        for call in (lambda: hc.acquire(self.h, "A", hostname="mini", now=naive),
                     lambda: hc.release(self.h, "A", now=naive)):
            hc_dir_before = self.listing()
            with self.assertRaises(hc.ClaimError) as ctx:
                call()
            self.assertEqual(ctx.exception.code, 3)
            self.assertIn("time zone", ctx.exception.message)
            self.assertFalse(self.sidecar.exists())
            self.assertEqual([n for n in self.listing() if n not in hc_dir_before], [])

    def test_uni3942_writer_refuses_a_record_its_reader_would_reject(self):
        # Any publish path (create, renew, takeover) goes through the one validator.
        def bad_record(session, hostname, acquired_at, now, ttl, extra=None):
            return {"session_id": session, "hostname": hostname, "acquired_at": iso(T0),
                    "renewed_at": iso(T0 - timedelta(minutes=1)),
                    "expires_at": iso(T0 + timedelta(hours=2))}

        with mock.patch.object(hc, "_record", bad_record):  # create
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(self.h, "A", hostname="mini", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("refusing to write", ctx.exception.message)
        self.assertFalse(self.sidecar.exists())
        reserved = self.dir / TMP_DIR
        self.assertEqual(sorted(p.name for p in reserved.iterdir()) if reserved.is_dir() else [], [])
        self.assertEqual([n for n in self.listing() if ".claim-" in n], [])

        hc.acquire(self.h, "A", hostname="mini", now=T0)
        before = self.sidecar.read_bytes()
        for session, now in (("A", T0 + timedelta(minutes=1)),        # renew
                             ("B", T0 + timedelta(hours=3))):         # takeover
            with self.subTest(session=session):
                with mock.patch.object(hc, "_record", bad_record):
                    with self.assertRaises(hc.ClaimError) as ctx:
                        hc.acquire(self.h, session, hostname="pc", now=now)
                self.assertEqual(ctx.exception.code, 3)
                self.assertIn("refusing to write", ctx.exception.message)
                self.assertEqual(self.sidecar.read_bytes(), before)

    def test_uni3942_dates_at_the_maximum_never_overflow(self):
        top = datetime.max.replace(microsecond=0, tzinfo=timezone.utc)
        # reader path: a valid claim expiring at the last representable second
        self.sidecar.write_text(json.dumps({
            "session_id": "A", "hostname": "mini", "acquired_at": iso(top - timedelta(hours=1)),
            "expires_at": iso(top)}))
        before = self.sidecar.read_bytes()
        with self.assertRaises(hc.ClaimError) as ctx:  # skew-margin comparison at datetime.max
            hc.acquire(self.h, "B", hostname="pc", now=top)
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.sidecar.read_bytes(), before)
        # writer path: renewing or creating would put the expiry past datetime.max
        for session in ("A", "C"):
            with self.subTest(session=session):
                if session == "C":
                    self.sidecar.unlink()
                with self.assertRaises(hc.ClaimError) as ctx:
                    hc.acquire(self.h, session, hostname="pc", now=top - timedelta(minutes=30))
                self.assertEqual(ctx.exception.code, 3)
                if session == "A":
                    self.assertEqual(self.sidecar.read_bytes(), before)
                else:
                    self.assertFalse(self.sidecar.exists())
        # an aware time whose UTC form is past datetime.max
        edge = datetime.max.replace(microsecond=0, tzinfo=timezone(timedelta(hours=-1)))
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "A", hostname="pc", now=edge)
        self.assertEqual(ctx.exception.code, 3)

    # 2. one handoff, two identities
    def test_uni3942_hard_linked_handoff_is_refused(self):
        other = self.dir / "b.md"
        os.link(self.handoff, other)
        for path in (self.h, str(other)):
            for call in (lambda: hc.acquire(path, "A", hostname="mini", now=T0),
                         lambda: hc.release(path, "A", now=T0),
                         lambda: hc.status(path)):
                with self.subTest(path=path):
                    with self.assertRaises(hc.ClaimError) as ctx:
                        call()
                    self.assertEqual(ctx.exception.code, 3)
                    self.assertIn("hard link", ctx.exception.message)
        self.assertEqual(self.listing(), sorted(["handoff-1.md", "b.md"]))
        other.unlink()
        self.assertEqual(hc.acquire(self.h, "A", hostname="mini", now=T0)[0], "CLAIMED")

    # 3. untrusted clock on the command line
    def test_uni3942_now_on_the_command_line_is_rejected(self):
        hc.acquire(self.h, "A", hostname="mini")  # live claim on the real clock
        before = (self.sidecar.read_bytes(), self.listing())
        future = iso(datetime.now(timezone.utc) + timedelta(hours=5))
        code, out = self.cli("acquire", self.h, "--now", future, session_env="B")
        self.assertEqual(code, 2, out)
        self.assertIn("unrecognized arguments", out)
        self.assertNotIn("TOOK_OVER", out)
        self.assertEqual((self.sidecar.read_bytes(), self.listing()), before)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                hc.main(["release", self.h, "--session", "A", "--now", future])
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual((self.sidecar.read_bytes(), self.listing()), before)

    # 4. lock error classification
    def fake_fcntl(self, err):
        calls = []

        def flock(fd, op):
            calls.append(op)
            raise err

        return types.SimpleNamespace(LOCK_EX=hc.fcntl.LOCK_EX, LOCK_NB=hc.fcntl.LOCK_NB, flock=flock), calls

    def test_uni3942_contended_lock_is_busy_after_the_deadline(self):
        fake, calls = self.fake_fcntl(OSError(errno.EWOULDBLOCK, "would block"))
        with mock.patch.object(hc, "fcntl", fake), mock.patch.object(hc, "LOCK_WAIT_SECONDS", 0.2):
            with self.assertRaises(hc.ClaimError) as ctx:
                hc.acquire(self.h, "A", hostname="mini", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("busy", ctx.exception.message)
        self.assertGreater(len(calls), 1)
        self.assertFalse(self.sidecar.exists())

    def test_uni3942_unsupported_locking_fails_at_once_naming_the_errno(self):
        # EACCES is a fcntl-lock contention code, not flock's: it must not be retried either.
        for num in sorted({errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENOLCK, errno.EACCES}):
            with self.subTest(errno=errno.errorcode[num]):
                fake, calls = self.fake_fcntl(OSError(num, os.strerror(num)))
                started = time.monotonic()
                with mock.patch.object(hc, "fcntl", fake), mock.patch.object(hc, "LOCK_WAIT_SECONDS", 2.0):
                    with self.assertRaises(hc.ClaimError) as ctx:
                        hc.acquire(self.h, "A", hostname="mini", now=T0)
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertEqual(len(calls), 1)
                self.assertEqual(ctx.exception.code, 3)
                self.assertIn("not supported", ctx.exception.message)
                self.assertIn(errno.errorcode[num], ctx.exception.message)
                self.assertNotIn("busy", ctx.exception.message)
                self.assertFalse(self.sidecar.exists())

    # 5. crash boundary and temp collection
    def own_temps(self):
        reserved = self.dir / TMP_DIR
        return sorted(n.name for n in reserved.iterdir()) if reserved.is_dir() else []

    def test_uni3942_crash_just_before_link_leaves_no_sidecar(self):
        self.assertEqual(run_crash_child(self.h, "before"), 0)
        self.assertFalse(self.sidecar.exists())
        self.assertEqual(len(self.own_temps()), 1, self.listing())  # the dead writer's temp
        code, out = self.cli("acquire", self.h, session_env="B")
        self.assertEqual(code, 0, out)
        self.assertIn("CLAIMED", out)
        self.assertEqual(self.assert_readable()["session_id"], "B")

    def test_uni3942_crash_just_after_link_leaves_a_complete_sidecar(self):
        self.assertEqual(run_crash_child(self.h, "after"), 0)
        claim = self.assert_readable()
        self.assertEqual((claim["session_id"], claim["hostname"]), ("A", "mini"))
        code, out = self.cli("acquire", self.h, session_env="B")
        self.assertEqual(code, 2, out)
        self.assertIn("session A", out)
        self.assertEqual(self.assert_readable()["session_id"], "A")

    def test_uni3942_stale_crash_leftover_is_never_deleted(self):
        # Documented limit (UNI-3942 round 3): the tool deletes nothing it did not create in
        # the same call, so a dead writer's temp stays until removed by hand.
        old = time.time() - 3600
        reserved = self.dir / TMP_DIR
        reserved.mkdir(mode=0o700)
        files = {
            reserved / "handoff-1.md.0123456789abcdef.tmp": "own stale temp",
            reserved / "other.md.0123456789abcdef.tmp": "other handoff temp",
            self.dir / ".handoff-1.md.claim-tmp-0123456789abcdef.tmp": "round-2 shape",
            self.dir / ".claim-abcdefgh": "round-1 shape",
        }
        for path, text in files.items():
            path.write_text(text)
            os.utime(path, (old, old))
        before = sorted(self.listing()), sorted(p.name for p in reserved.iterdir())
        self.assertEqual(hc.acquire(self.h, "A", hostname="mini", now=T0)[0], "CLAIMED")
        self.assertEqual(hc.acquire(self.h, "A", hostname="mini", now=T0 + timedelta(minutes=5))[0],
                         "RENEWED")
        for path, text in files.items():
            self.assertEqual(path.read_text(), text, path.name)
        self.assertEqual(sorted(p.name for p in reserved.iterdir()), before[1])
        self.assertEqual(sorted(self.listing()), sorted(before[0] + ["handoff-1.md.claim.json",
                                                                     "handoff-1.md.claim.lock"]))

    def test_uni3942_case_variant_reserved_folder_never_loses_a_handoff(self):
        # Review round-2 reproduction: on a case-insensitive volume .HANDOFF-CLAIM-TMP is the
        # reserved folder; a handoff inside it must survive another handoff's acquire.
        job = self.dir / "job.md"
        job.write_text("# job\n")
        variant = self.dir / TMP_DIR.upper()
        variant.mkdir(mode=0o700)
        if not (self.dir / TMP_DIR).exists() or not os.path.samefile(variant, self.dir / TMP_DIR):
            self.skipTest("volume is case-sensitive: .HANDOFF-CLAIM-TMP is not the reserved folder")
        inner = variant / "job.md.0123456789abcdef.tmp"
        inner.write_bytes(b"# separate handoff B\n")
        os.utime(inner, (1, 1))
        self.assertEqual(hc.acquire(str(inner), "B", hostname="pc", now=T0)[0], "CLAIMED")
        self.assertEqual(hc.acquire(str(job), "A", hostname="mini", now=T0)[0], "CLAIMED")
        self.assertEqual(inner.read_bytes(), b"# separate handoff B\n")
        self.assertEqual(hc.release(str(inner), "B", now=T0)[0], "RELEASED")
        self.assertEqual(hc.release(str(job), "A", now=T0)[0], "RELEASED")

    def test_uni3942_collection_never_deletes_a_handoff_named_like_a_temp(self):
        # Review reproduction: a handoff whose name has the round-2 temp shape, 120 s old.
        a = self.dir / "a.md"
        a.write_text("# a\n")
        lookalike = self.dir / ".a.md.claim-tmp-0123456789abcdef.tmp"
        lookalike.write_bytes(b"# independent handoff B\n")
        old = time.time() - 120
        os.utime(lookalike, (old, old))
        self.assertEqual(hc.acquire(str(lookalike), "B", hostname="pc", now=T0)[0], "CLAIMED")
        self.assertEqual(hc.acquire(str(a), "A", hostname="mini", now=T0)[0], "CLAIMED")
        self.assertEqual(lookalike.read_bytes(), b"# independent handoff B\n")
        self.assertEqual(hc.release(str(lookalike), "B", now=T0)[0], "RELEASED")
        self.assertEqual(hc.release(str(a), "A", now=T0)[0], "RELEASED")

    def test_uni3942_reserved_temp_folder_that_is_a_link_or_file_is_refused(self):
        elsewhere = Path(tempfile.mkdtemp(prefix="handoff-claim-elsewhere-"))
        self.addCleanup(shutil.rmtree, elsewhere, True)
        victim = elsewhere / "handoff-1.md.0123456789abcdef.tmp"
        victim.write_text("keep")
        old = time.time() - 120
        os.utime(victim, (old, old))
        reserved = self.dir / TMP_DIR
        os.symlink(elsewhere, reserved)
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "A", hostname="mini", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn(TMP_DIR, ctx.exception.message)
        self.assertEqual(victim.read_text(), "keep")
        self.assertEqual(sorted(p.name for p in elsewhere.iterdir()), [victim.name])
        self.assertFalse(self.sidecar.exists())
        reserved.unlink()
        reserved.write_text("not a folder")
        with self.assertRaises(hc.ClaimError) as ctx:
            hc.acquire(self.h, "A", hostname="mini", now=T0)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn(TMP_DIR, ctx.exception.message)
        self.assertEqual(reserved.read_text(), "not a folder")
        self.assertFalse(self.sidecar.exists())

    def test_uni3942_reserved_temp_folder_is_private(self):
        hc.acquire(self.h, "A", hostname="mini", now=T0)
        reserved = self.dir / TMP_DIR
        self.assertTrue(reserved.is_dir() and not reserved.is_symlink())
        self.assertEqual(reserved.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(p.name for p in reserved.iterdir()), [])

if __name__ == "__main__":
    unittest.main()
