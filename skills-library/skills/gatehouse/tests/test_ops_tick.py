"""Tests for the Gatehouse operations layer (skills/gatehouse/ops): tick, lane pulse, watchdog.

No network and no real CLI calls: every probe is a fake. Run from the worktree root:
  python3 -B -m pytest -p no:cacheprovider -q skills/gatehouse/tests/test_ops_tick.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

OPS = Path(__file__).resolve().parent.parent / "ops"
sys.path.insert(0, str(OPS))

import atomic_io  # noqa: E402
import lanes  # noqa: E402
import tick  # noqa: E402

T0 = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone(timedelta(hours=10)))
SIX_KEYS = {"tick_at", "tick_status", "active_baton", "heartbeat_age", "lane_table", "last_watchdog_check"}


def live_probes(**override):
    probes = {name: (lambda: ("LIVE", "fake ok")) for name in lanes.LANE_ORDER}
    probes["abliteration"] = lambda: ("NOT PROBED", "fake")
    probes["openrouter"] = lambda: ("NOT PROBED", "fake")
    probes.update(override)
    return probes


def down(detail="fake down"):
    return lambda: ("DOWN", detail)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ops = self.root / "ops"
        self.ledger = self.root / "ledger.md"
        self.ledger.write_text("# ledger\nline\n", encoding="utf-8")
        self.heart = self.root / "heartbeat.txt"
        self.heart.write_text("beat", encoding="utf-8")
        self.set_heart_age(60, T0)

    def set_heart_age(self, seconds, now):
        stamp = (now - timedelta(seconds=seconds)).timestamp()
        os.utime(self.heart, (stamp, stamp))

    def tick(self, now=T0, probes=None, heartbeat=None, **kw):
        return tick.run_tick(
            ops_dir=self.ops, now=now, probes=probes or live_probes(),
            heartbeat=self.heart if heartbeat is None else heartbeat,
            ledger=self.ledger, baton=kw.pop("baton", None), **kw)

    def state(self):
        return json.loads((self.ops / "state.json").read_text(encoding="utf-8"))

    def receipts(self):
        path = self.ops / "model-receipts.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class StateFile(Base):
    def test_state_json_has_exactly_six_keys(self):
        self.tick()
        self.assertEqual(set(self.state()), SIX_KEYS)

    def test_state_values_are_typed(self):
        self.tick()
        s = self.state()
        self.assertIn(s["tick_status"], ("OK", "DEGRADED", "BLOCKED"))
        self.assertEqual(s["active_baton"], "none")
        self.assertIsInstance(s["lane_table"], list)
        self.assertEqual(len(s["lane_table"]), 6)
        self.assertEqual(s["heartbeat_age"], 60)
        self.assertTrue(s["tick_at"].endswith("+10:00"))

    def test_baton_text_is_read(self):
        baton = self.root / "BUILD-BATON.md"
        baton.write_text("Baton: builder-1 holds it\n", encoding="utf-8")
        self.tick(baton=baton)
        self.assertIn("builder-1", self.state()["active_baton"])

    def test_atomic_write_survives_simulated_crash(self):
        self.tick()
        before = (self.ops / "state.json").read_bytes()
        names_before = sorted(p.name for p in self.ops.iterdir())
        with mock.patch("tick.os.replace", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                self.tick(now=T0 + timedelta(minutes=15))
        self.assertEqual((self.ops / "state.json").read_bytes(), before)
        # Any temp name, not just *.tmp: a leaked temp file is any new entry in the folder.
        self.assertEqual(sorted(p.name for p in self.ops.iterdir()), names_before)

    def test_crash_in_probe_phase_leaves_old_state(self):
        self.tick()
        before = (self.ops / "state.json").read_bytes()

        def boom():
            raise KeyboardInterrupt("simulated kill")
        with self.assertRaises(KeyboardInterrupt):
            self.tick(now=T0 + timedelta(minutes=15), probes=live_probes(codex=boom))
        self.assertEqual((self.ops / "state.json").read_bytes(), before)

    def test_missed_tick_sets_previous_tick_missed(self):
        self.tick()
        self.assertFalse(self.state()["last_watchdog_check"]["previous_tick_missed"])
        self.tick(now=T0 + timedelta(minutes=16))
        self.assertFalse(self.state()["last_watchdog_check"]["previous_tick_missed"])
        self.tick(now=T0 + timedelta(minutes=16 + 25))
        self.assertTrue(self.state()["last_watchdog_check"]["previous_tick_missed"])
        last = json.loads((self.ops / "tick-log.jsonl").read_text().splitlines()[-1])
        self.assertTrue(last["previous_tick_missed"])

    def test_tick_log_gets_one_line_per_tick(self):
        self.tick()
        self.tick(now=T0 + timedelta(minutes=15))
        self.assertEqual(len((self.ops / "tick-log.jsonl").read_text().splitlines()), 2)

    def test_tick_touches_its_own_heartbeat(self):
        self.tick()
        self.assertTrue((self.ops / "tick-heartbeat.txt").exists())


class Render(Base):
    def test_render_is_pure_function_of_state(self):
        self.tick()
        s = self.state()
        a = tick.render(s, T0)
        self.assertEqual(a, tick.render(json.loads(json.dumps(s)), T0))
        self.assertEqual(a, (self.ops / "STATUS.html").read_text(encoding="utf-8"))
        self.assertNotEqual(a, tick.render(s, T0 + timedelta(hours=3)))

    def test_page_has_stale_banner_script_and_threshold(self):
        self.tick()
        page = (self.ops / "STATUS.html").read_text(encoding="utf-8")
        self.assertIn("<script>", page)
        self.assertIn("STALE_AFTER_S = 1800", page)
        self.assertIn("LATE_AFTER_S = 1020", page)
        self.assertIn("STALE", page)
        self.assertIn("LATE", page)
        self.assertIn('http-equiv="refresh" content="60"', page)
        self.assertIn(self.state()["tick_at"], page)

    def test_lane_table_is_first_thing_under_heading(self):
        self.tick()
        page = (self.ops / "STATUS.html").read_text(encoding="utf-8")
        h1 = page.index("</h1>")
        self.assertTrue(page[h1 + 5:].lstrip().startswith("<table"))

    def test_server_side_banner_when_old(self):
        self.tick()
        s = self.state()
        self.assertIn("STALE: no tick since", tick.render(s, T0 + timedelta(minutes=40)))

    def test_html_is_escaped(self):
        self.tick(probes=live_probes(codex=lambda: ("LIVE", "<b>x</b>")))
        page = (self.ops / "STATUS.html").read_text(encoding="utf-8")
        self.assertNotIn("<b>x</b>", page)


class Watchdog(Base):
    def test_old_heartbeat_raises_named_alert_everywhere(self):
        self.set_heart_age(21 * 60, T0)
        self.tick()
        s = self.state()
        self.assertEqual(s["tick_status"], "BLOCKED")
        w = s["last_watchdog_check"]
        self.assertTrue(w["alert"])
        self.assertEqual(w["heartbeat_path"], str(self.heart))
        alerts = (self.ops / "ALERTS.log").read_text(encoding="utf-8")
        self.assertIn("ALERT heartbeat-stale: " + str(self.heart) + " last written", alerts)
        self.assertIn("21 minutes ago", alerts)
        self.assertIn("ALERT heartbeat-stale", (self.ops / "STATUS.html").read_text(encoding="utf-8"))
        snaps = list((self.ops / "snapshots").glob("ledger-*.md"))
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0].read_text(), self.ledger.read_text())

    def test_alert_and_snapshot_once_per_outage(self):
        self.set_heart_age(30 * 60, T0)
        self.tick()
        self.set_heart_age(45 * 60, T0 + timedelta(minutes=15))
        self.tick(now=T0 + timedelta(minutes=15))
        self.assertEqual(len((self.ops / "ALERTS.log").read_text().splitlines()), 1)
        self.assertEqual(len(list((self.ops / "snapshots").glob("ledger-*.md"))), 1)
        self.assertEqual(self.state()["tick_status"], "BLOCKED")
        # recovery, then a new outage writes a second line
        self.set_heart_age(30, T0 + timedelta(minutes=30))
        self.tick(now=T0 + timedelta(minutes=30))
        self.assertEqual(self.state()["tick_status"], "OK")
        self.set_heart_age(40 * 60, T0 + timedelta(minutes=45))
        self.tick(now=T0 + timedelta(minutes=45))
        self.assertEqual(len((self.ops / "ALERTS.log").read_text().splitlines()), 2)

    def test_missing_heartbeat_is_an_alert(self):
        self.tick(heartbeat=self.root / "nope.txt")
        s = self.state()
        self.assertEqual(s["tick_status"], "BLOCKED")
        self.assertIsNone(s["heartbeat_age"])
        self.assertTrue(s["last_watchdog_check"]["alert"])
        self.assertIn("ALERT heartbeat-missing", (self.ops / "ALERTS.log").read_text())

    def test_fresh_heartbeat_no_alert(self):
        self.tick()
        w = self.state()["last_watchdog_check"]
        self.assertFalse(w["alert"])
        self.assertFalse((self.ops / "ALERTS.log").exists())
        self.assertFalse((self.ops / "snapshots").exists())
        self.assertEqual(self.state()["tick_status"], "OK")

    def test_exactly_twenty_minutes_is_not_yet_an_alert(self):
        self.set_heart_age(20 * 60, T0)
        self.tick()
        self.assertFalse(self.state()["last_watchdog_check"]["alert"])


class LaneHealth(Base):
    def test_probe_failure_is_down_with_last_seen_kept(self):
        self.tick()
        seen = {r["lane"]: r["last_seen"] for r in self.state()["lane_table"]}["codex"]
        self.assertIsNotNone(seen)
        self.tick(now=T0 + timedelta(minutes=15), probes=live_probes(codex=down()))
        row = {r["lane"]: r for r in self.state()["lane_table"]}["codex"]
        self.assertEqual(row["status"], "DOWN")
        self.assertEqual(row["last_seen"], seen)
        self.assertEqual(self.state()["tick_status"], "DEGRADED")

    def test_probe_exception_is_down(self):
        def boom():
            raise RuntimeError("timeout")
        self.tick(probes=live_probes(codex=boom))
        row = {r["lane"]: r for r in self.state()["lane_table"]}["codex"]
        self.assertEqual(row["status"], "DOWN")
        self.assertIn("timeout", row["detail"])

    def test_row_shape(self):
        self.tick()
        for row in self.state()["lane_table"]:
            self.assertEqual(set(row) - {"incident"}, {"lane", "status", "last_seen", "detail", "role"})
            self.assertIn(row["status"], ("LIVE", "DEGRADED", "DOWN", "NOT PROBED"))

    def test_down_two_ticks_gives_exactly_one_incident(self):
        for i in range(4):
            self.tick(now=T0 + timedelta(minutes=15 * i), probes=live_probes(codex=down("no login")))
            if i == 0:
                self.assertEqual(self.receipts(), [])
        rows = self.receipts()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "lane_down")
        self.assertEqual(rows[0]["lane"], "codex")
        self.assertEqual(rows[0]["ticks_down"], 2)
        self.assertEqual(rows[0]["detail"], "no login")
        row = {r["lane"]: r for r in self.state()["lane_table"]}["codex"]
        self.assertTrue(row["incident"])
        self.assertIn("INCIDENT", (self.ops / "STATUS.html").read_text())

    def test_recovery_clears_incident_and_allows_a_new_one(self):
        for i in range(2):
            self.tick(now=T0 + timedelta(minutes=15 * i), probes=live_probes(codex=down()))
        self.tick(now=T0 + timedelta(minutes=30))
        row = {r["lane"]: r for r in self.state()["lane_table"]}["codex"]
        self.assertFalse(row.get("incident", False))
        for i in range(3, 5):
            self.tick(now=T0 + timedelta(minutes=15 * i), probes=live_probes(codex=down()))
        self.assertEqual(len(self.receipts()), 2)

    def test_custom_receipts_path(self):
        target = self.root / "elsewhere.jsonl"
        for i in range(2):
            self.tick(now=T0 + timedelta(minutes=15 * i), probes=live_probes(codex=down()), receipts=target)
        self.assertEqual(len(target.read_text().splitlines()), 1)

    def test_cursor_down_never_changes_status_or_other_lanes(self):
        self.tick()
        base = {r["lane"]: r for r in self.state()["lane_table"]}
        for i in range(1, 4):
            self.set_heart_age(60, T0 + timedelta(minutes=15 * i))
            self.tick(now=T0 + timedelta(minutes=15 * i),
                      probes=live_probes(cursor=down("plan exhausted")))
        after = {r["lane"]: r for r in self.state()["lane_table"]}
        self.assertEqual(self.state()["tick_status"], "OK")
        self.assertEqual(after["cursor"]["status"], "DOWN")
        for name in after:
            if name != "cursor":
                self.assertEqual(after[name]["status"], base[name]["status"])
                self.assertEqual(after[name]["detail"], base[name]["detail"])
        self.assertIn("never judge", after["cursor"]["role"])

    def test_tick_status_function_ignores_side_lanes(self):
        rows = [{"lane": n, "status": "DOWN"} for n in ("cursor", "jev", "abliteration", "openrouter")]
        rows += [{"lane": "codex", "status": "LIVE"}, {"lane": "claude", "status": "LIVE"}]
        self.assertEqual(lanes.tick_status(rows, alert_active=False), "OK")
        rows[-1]["status"] = "DOWN"
        self.assertEqual(lanes.tick_status(rows, alert_active=False), "DEGRADED")
        self.assertEqual(lanes.tick_status(rows, alert_active=True), "BLOCKED")

    def test_cursor_is_not_able_to_block(self):
        src = (OPS / "lanes.py").read_text(encoding="utf-8")
        body = src.split("def tick_status", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("cursor", body)


class RealProbes(unittest.TestCase):
    """default_probes with an injected runner and opener: nothing real is called."""

    def setUp(self):
        self.cmds = []

        def run(cmd, timeout=10):
            self.cmds.append(list(cmd))
            if cmd[0] == "codex":
                return 0, "Logged in using ChatGPT"
            return 0, "ok"

        def opener(*a, **k):
            raise AssertionError("opener must not be called")
        self.run, self.opener = run, opener

    def probes(self, **kw):
        return lanes.default_probes(run=kw.get("run", self.run), opener=kw.get("opener", self.opener),
                                    quota_reader=lambda: "UNKNOWN (no reader found)")

    def test_abliteration_and_openrouter_not_probed_and_make_no_call(self):
        probes = self.probes()
        for name in ("abliteration", "openrouter"):
            status, detail = probes[name]()
            self.assertEqual(status, "NOT PROBED")
            self.assertIn("accounts-only rule (founder, 26/10/2026); no call made", detail)
        self.assertEqual(self.cmds, [])

    def test_jev_never_requests_secret_value(self):
        seen = []

        def opener(req, timeout=None):
            seen.append(req)
            return mock.MagicMock()
        status, _ = self.probes(opener=opener)["jev"]()
        self.assertEqual(status, "LIVE")
        cmd = self.cmds[0]
        self.assertEqual(cmd[:2], ["security", "find-generic-password"])
        self.assertIn("typesafe-api-key", cmd)
        for flag in ("-w", "-g", "-G"):
            self.assertNotIn(flag, cmd)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].full_url, "https://api.typesafe.ai")
        self.assertEqual(seen[0].get_header("Authorization"), None)

    def test_jev_missing_key_is_down_without_network(self):
        run = lambda cmd, timeout=10: (44, "")  # noqa: E731
        status, detail = self.probes(run=run)["jev"]()
        self.assertEqual(status, "DOWN")
        self.assertIn("key", detail)

    def test_jev_http_error_still_counts_as_reachable(self):
        import urllib.error

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)
        self.assertEqual(self.probes(opener=opener)["jev"]()[0], "LIVE")

    def test_jev_network_failure_is_down(self):
        import urllib.error

        def opener(req, timeout=None):
            raise urllib.error.URLError("dns")
        self.assertEqual(self.probes(opener=opener)["jev"]()[0], "DOWN")

    def test_codex_logged_in_with_unknown_quota_says_unknown(self):
        status, detail = self.probes()["codex"]()
        self.assertEqual(status, "LIVE")
        self.assertIn("UNKNOWN", detail)
        self.assertEqual(self.cmds[0], ["codex", "login", "status"])

    def test_codex_login_failure_is_down(self):
        run = lambda cmd, timeout=10: (1, "Not logged in")  # noqa: E731
        self.assertEqual(self.probes(run=run)["codex"]()[0], "DOWN")

    def test_codex_quota_reached_is_degraded(self):
        p = lanes.default_probes(run=self.run, opener=self.opener,
                                 quota_reader=lambda: "primary 100% used, resets soon")
        self.assertEqual(p["codex"]()[0], "DEGRADED")

    def test_claude_uses_pgrep(self):
        status, _ = self.probes()["claude"]()
        self.assertEqual(status, "LIVE")
        self.assertEqual(self.cmds[0][0], "pgrep")
        run = lambda cmd, timeout=10: (1, "")  # noqa: E731
        self.assertEqual(self.probes(run=run)["claude"]()[0], "DOWN")

    def test_cursor_failure_is_down_and_never_retried(self):
        calls = []

        def run(cmd, timeout=10):
            calls.append(cmd)
            return 1, "plan exhausted"
        status, _ = self.probes(run=run)["cursor"]()
        self.assertEqual(status, "DOWN")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ["agent", "status"])

    def test_every_real_command_has_a_hard_timeout(self):
        src = (OPS / "lanes.py").read_text(encoding="utf-8")
        self.assertIn("PROBE_TIMEOUT_S = 10", src)

    def test_quota_reader_reads_newest_rollout(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = Path(tmp) / "sessions" / "2026" / "11" / "17"
            day.mkdir(parents=True)
            line = json.dumps({"payload": {"rate_limits": {
                "primary": {"used_percent": 12.0}, "secondary": {"used_percent": 30.0}}}})
            (day / "rollout-2026-11-17T01-00-00-a.jsonl").write_text("x\n" + line + "\n")
            text = lanes.codex_quota(home=Path(tmp))
            self.assertIn("12", text)
            self.assertIn("30", text)
            self.assertNotIn("UNKNOWN", text)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("UNKNOWN", lanes.codex_quota(home=Path(tmp)))


class Substitution(unittest.TestCase):
    def test_row_only_when_models_differ(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.jsonl"
            self.assertFalse(lanes.substitution_incident("m-a", "m-a", "codex", receipts=path))
            self.assertFalse(path.exists())
            self.assertTrue(lanes.substitution_incident("m-a", "m-b", "codex", receipts=path))
            rows = [json.loads(x) for x in path.read_text().splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["kind"], "model_substitution")
            self.assertEqual((rows[0]["requested_model"], rows[0]["actual_model"], rows[0]["lane"]),
                             ("m-a", "m-b", "codex"))
            self.assertIn("time", rows[0])


class CheckScripts(unittest.TestCase):
    def run_check(self, script, root):
        return subprocess.run([sys.executable, "-B", str(OPS / script), "--root", str(root)],
                              capture_output=True, text=True, timeout=60)

    def test_real_ops_folder_passes_both(self):
        for script in ("check_no_api_lane_probe.py", "check_no_emoji.py"):
            r = subprocess.run([sys.executable, "-B", str(OPS / script)], capture_output=True,
                               text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_api_probe_check_fails_on_planted_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "clean.py").write_text("label = 'openrouter NOT PROBED'\n")
            self.assertEqual(self.run_check("check_no_api_lane_probe.py", tmp).returncode, 0)
            for bad in ('urlopen("https://openrouter.ai/api/v1")',
                        'x = "abliteration"  # curl it',
                        'requests.get("abliteration")'):
                Path(tmp, "planted.py").write_text(bad + "\n")
                r = self.run_check("check_no_api_lane_probe.py", tmp)
                self.assertEqual(r.returncode, 1, bad)
                self.assertIn("planted.py", r.stdout)

    def test_emoji_check_fails_on_planted_char(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "plain.md").write_text("plain words\n", encoding="utf-8")
            self.assertEqual(self.run_check("check_no_emoji.py", tmp).returncode, 0)
            for code in (0x1F600, 0x2705, 0xFE0F, 0x1FAFF, 0x1F000):
                Path(tmp, "planted.md").write_text("text " + chr(code) + "\n", encoding="utf-8")
                r = self.run_check("check_no_emoji.py", tmp)
                self.assertEqual(r.returncode, 1, hex(code))
                self.assertIn("planted.md", r.stdout)


class FileLayout(unittest.TestCase):
    """The estate runner executes this file directly, so only what is defined above the
    `unittest.main()` guard runs there. On 17/11/2026 the guard sat mid-file and the runner
    ran 43 of 75 tests while pytest ran them all."""

    def test_main_guard_is_the_last_statement(self):
        import ast
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        guards = [i for i, node in enumerate(tree.body)
                  if isinstance(node, ast.If) and "__main__" in ast.dump(node.test)]
        self.assertEqual(guards, [len(tree.body) - 1],
                         "the __main__ guard must appear once, as the last statement of the file")


# --- fleet_probe: the heartbeat file follows Mission Control's last_seen, and a failed read never refreshes it
import importlib.util as _ilu
import os as _os
import tempfile as _tempfile
import unittest as _unittest
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
from pathlib import Path as _Path

_FP = _Path(__file__).resolve().parents[1] / "ops" / "fleet_probe.py"
_spec = _ilu.spec_from_file_location("gatehouse_fleet_probe", _FP)
fleet_probe = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(fleet_probe)


class FleetProbe(_unittest.TestCase):
    def setUp(self):
        self.dir = _Path(_tempfile.mkdtemp())
        self.now = _dt(2026, 11, 17, 13, 0, 0, tzinfo=_tz.utc)

    def fleet(self, minutes_ago, host="Phills-Mac-mini"):
        seen = (self.now - _td(minutes=minutes_ago)).isoformat()
        return {"machines": [{"host": host, "status": "working", "last_seen": seen},
                             {"host": "Other", "status": "online", "last_seen": "2026-11-15T13:38:19+00:00"}]}

    def test_heartbeat_file_takes_the_servers_last_seen(self):
        fleet_probe.stamp(self.dir, "Phills-Mac-mini", self.fleet(3), self.now)
        age = self.now.timestamp() - (self.dir / "fleet-heartbeat.txt").stat().st_mtime
        self.assertAlmostEqual(age, 180, delta=2)

    def test_old_last_seen_makes_the_file_old(self):
        fleet_probe.stamp(self.dir, "Phills-Mac-mini", self.fleet(45), self.now)
        age = self.now.timestamp() - (self.dir / "fleet-heartbeat.txt").stat().st_mtime
        self.assertGreater(age, 20 * 60)

    def test_host_missing_does_not_touch_the_file(self):
        fleet_probe.stamp(self.dir, "Phills-Mac-mini", self.fleet(3), self.now)
        before = (self.dir / "fleet-heartbeat.txt").stat().st_mtime
        later = self.now + _td(hours=1)
        summary = fleet_probe.stamp(self.dir, "Phills-Mac-mini", self.fleet(1, host="phills-mac-mini"), later)
        self.assertFalse(summary["host_found"])  # a name differing only in case is another machine
        self.assertEqual((self.dir / "fleet-heartbeat.txt").stat().st_mtime, before)

    def test_failed_read_exits_1_and_does_not_create_a_heartbeat(self):
        code = fleet_probe.main(["--dir", str(self.dir), "--url", "https://example.invalid",
                                 "--host", "Phills-Mac-mini", "--key-cmd", "/usr/bin/false"])
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "fleet-heartbeat.txt").exists())
        self.assertIn("error", (self.dir / "fleet-machines.json").read_text())

    # --- nothing a key command prints may reach a file or this script's own output
    FAKE = "f" * 20 + "0123456789abcdef" * 2 + "e" * 12  # 64 hex characters, shaped like a fleet key

    def wrapper(self, body):
        path = self.dir / "key-wrapper.sh"
        path.write_text("#!/bin/sh\n" + body + "\n")
        _os.chmod(path, 0o700)
        return str(path)

    def run_main(self, key_cmd, url="http://127.0.0.1:9"):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fleet_probe.main(["--dir", str(self.dir), "--url", url,
                                     "--host", "Phills-Mac-mini", "--key-cmd", key_cmd])
        written = "".join(p.read_text(errors="replace") for p in self.dir.iterdir()
                          if p.is_file() and p.name != "key-wrapper.sh")
        return code, out.getvalue() + err.getvalue(), written

    def test_key_on_wrapper_stderr_is_never_written_or_printed(self):
        code, printed, written = self.run_main(self.wrapper(f'echo "{self.FAKE}" >&2\nexit 7'))
        self.assertEqual(code, 1)
        self.assertNotIn(self.FAKE, printed)
        self.assertNotIn(self.FAKE, written)
        self.assertIn("error", written)  # the failure is still recorded, by a fixed reason

    def test_key_on_wrapper_stdout_with_failing_exit_is_never_written_or_printed(self):
        code, printed, written = self.run_main(self.wrapper(f'echo "{self.FAKE}"\nexit 3'))
        self.assertEqual(code, 1)
        self.assertNotIn(self.FAKE, printed)
        self.assertNotIn(self.FAKE, written)

    def test_good_key_with_failed_fleet_read_is_never_written_or_printed(self):
        code, printed, written = self.run_main(self.wrapper(f'echo "{self.FAKE}"'))  # nothing listens on port 9
        self.assertEqual(code, 1)
        self.assertNotIn(self.FAKE, printed)
        self.assertNotIn(self.FAKE, written)
        self.assertFalse((self.dir / "fleet-heartbeat.txt").exists())

    def test_key_that_could_alter_the_curl_config_is_refused_before_curl(self):
        calls = []
        real = fleet_probe.fetch_fleet
        fleet_probe.fetch_fleet = lambda url, key: calls.append(key) or {}
        try:
            for bad in ('abc"\\nurl = "http://127.0.0.1:9/x', "two words", "short"):
                code, printed, written = self.run_main(self.wrapper(f"printf '%s' '{bad}'"))
                self.assertEqual(code, 1, bad)
                self.assertNotIn(bad, printed + written)
        finally:
            fleet_probe.fetch_fleet = real
        self.assertEqual(calls, [])

    def test_error_text_is_one_of_the_fixed_reasons(self):
        for body in (f'echo "{self.FAKE}" >&2\nexit 7', f'echo "{self.FAKE}"'):
            self.run_main(self.wrapper(body))
            error = json.loads((self.dir / "fleet-machines.json").read_text())["error"]
            self.assertIn(error, fleet_probe.REASONS.values())

    def test_key_is_never_placed_in_an_argument_list(self):
        source = _FP.read_text()
        self.assertIn('["/usr/bin/curl", "-K", "-"]', source)
        self.assertNotIn('"-H"', source)


# --- U4: fleet sync honesty row. Never presume the sync is fine.
import sync_status  # noqa: E402


class SyncStatus(Base):
    def setUp(self):
        super().setUp()
        self.sync = self.root / "sync-status.json"

    def write(self, age_hours, result="ok", now=T0):
        stamp = (now - timedelta(hours=age_hours)).isoformat(timespec="seconds")
        self.sync.write_text(json.dumps({"last_sync_at": stamp, "result": result}), encoding="utf-8")

    def test_fresh_ok_is_live(self):
        self.write(1)
        row = sync_status.sync_row(self.sync, T0)
        self.assertEqual(row["status"], "LIVE")
        self.assertEqual(row["lane"], "fleet-sync")
        self.assertEqual(row["role"], "skills library sync on this machine")
        self.assertEqual(set(row), {"lane", "status", "last_seen", "detail", "role"})

    def test_ok_but_seven_hours_old_is_failed_and_says_silent(self):
        self.write(7)
        row = sync_status.sync_row(self.sync, T0)
        self.assertEqual(row["status"], "FAILED")
        self.assertIn("silent", row["detail"])
        self.assertIn("7 hours", row["detail"])

    def test_failed_result_is_failed(self):
        self.write(0.1, result="failed")
        self.assertEqual(sync_status.sync_row(self.sync, T0)["status"], "FAILED")

    def test_unknown_result_is_failed(self):
        self.write(0.1, result="maybe")
        self.assertEqual(sync_status.sync_row(self.sync, T0)["status"], "FAILED")

    def test_missing_file_is_failed(self):
        row = sync_status.sync_row(self.sync, T0)
        self.assertEqual(row["status"], "FAILED")
        self.assertIn("no status file", row["detail"])

    def test_corrupt_file_is_failed(self):
        self.sync.write_text("{not json", encoding="utf-8")
        self.assertEqual(sync_status.sync_row(self.sync, T0)["status"], "FAILED")
        self.sync.write_text(json.dumps({"result": "ok"}), encoding="utf-8")
        self.assertEqual(sync_status.sync_row(self.sync, T0)["status"], "FAILED")
        self.sync.write_text(json.dumps({"last_sync_at": "yesterday", "result": "ok"}), encoding="utf-8")
        self.assertEqual(sync_status.sync_row(self.sync, T0)["status"], "FAILED")

    def test_future_timestamp_is_failed(self):
        self.write(-3)
        self.assertEqual(sync_status.sync_row(self.sync, T0)["status"], "FAILED")

    def test_record_crash_leaves_old_file_and_no_temp_file(self):
        sync_status.record(self.sync, "ok", "first", now=T0)
        before = self.sync.read_bytes()
        names_before = sorted(p.name for p in self.sync.parent.iterdir())
        with mock.patch("sync_status.os.replace", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                sync_status.record(self.sync, "failed", "second", now=T0)
        self.assertEqual(self.sync.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.sync.parent.iterdir()), names_before)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(OPS / "sync_status.py"), *args],
                              capture_output=True, text=True, timeout=30)

    def test_record_cli_round_trips(self):
        done = self.run_cli("record", "--path", str(self.sync), "--result", "ok", "--detail", "in sync")
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(self.sync.read_text(encoding="utf-8"))
        self.assertEqual(data["result"], "ok")
        self.assertEqual(data["detail"], "in sync")
        now = datetime.now().astimezone()
        self.assertEqual(sync_status.sync_row(self.sync, now)["status"], "LIVE")
        self.assertEqual([p.name for p in self.sync.parent.iterdir() if p.name.startswith("sync-status.json")],
                         ["sync-status.json"])
        self.run_cli("record", "--path", str(self.sync), "--result", "failed")
        self.assertEqual(sync_status.sync_row(self.sync, now)["status"], "FAILED")

    def test_record_cli_rejects_other_results(self):
        self.assertNotEqual(self.run_cli("record", "--path", str(self.sync), "--result", "fine").returncode, 0)
        self.assertFalse(self.sync.exists())

    def test_tick_with_failed_sync_is_degraded(self):
        self.write(7)
        self.tick(sync_status_path=self.sync)
        state = self.state()
        row = [r for r in state["lane_table"] if r["lane"] == "fleet-sync"][0]
        self.assertEqual(row["status"], "FAILED")
        self.assertEqual(state["tick_status"], "DEGRADED")
        self.assertIn("FAILED", (self.ops / "STATUS.html").read_text(encoding="utf-8"))

    def test_tick_with_live_sync_stays_ok(self):
        self.write(1)
        self.tick(sync_status_path=self.sync)
        self.assertEqual(self.state()["tick_status"], "OK")

    def test_failed_sync_never_beats_the_alert(self):
        self.write(7)
        self.set_heart_age(3600, T0)
        self.tick(sync_status_path=self.sync)
        self.assertEqual(self.state()["tick_status"], "BLOCKED")

    def test_tick_without_the_flag_has_no_sync_row(self):
        self.tick()
        self.assertNotIn("fleet-sync", [r["lane"] for r in self.state()["lane_table"]])

    def test_cli_flag_wires_the_row(self):
        self.write(7, now=datetime.now().astimezone())
        done = subprocess.run(
            [sys.executable, "-B", str(OPS / "tick.py"), "--dir", str(self.ops), "--once",
             "--heartbeat", str(self.heart), "--sync-status", str(self.sync)],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("fleet-sync", [r["lane"] for r in self.state()["lane_table"]])


# --- U5: model receipts hook. Metadata only; never the command, prompt or output text.
HOOK = OPS / "receipts_hook.py"
RECEIPT_KEYS = {"time", "lane", "requested_model", "actual_model", "worktree", "cost_estimate", "source"}


class ReceiptsHook(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "sub" / "model-receipts.jsonl"

    def fire(self, payload, raw=None):
        env = dict(os.environ, MC_RECEIPTS_PATH=str(self.path))
        done = subprocess.run([sys.executable, "-B", str(HOOK)], input=raw if raw is not None else json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")
        self.assertEqual(done.stderr, "")
        return done

    def rows(self):
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def bash(self, command, response=None):
        return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/work/tree",
                "tool_response": response or {"stdout": "", "stderr": ""}}

    def test_agent_call_writes_one_row_with_the_seven_keys(self):
        self.fire({"tool_name": "Agent", "tool_input": {"model": "sonnet", "prompt": "do it"},
                   "cwd": "/work/tree", "tool_response": {"content": "done"}})
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), RECEIPT_KEYS)
        self.assertEqual(rows[0]["lane"], "claude-subagent")
        self.assertEqual(rows[0]["requested_model"], "sonnet")
        self.assertEqual(rows[0]["actual_model"], "UNKNOWN")
        self.assertEqual(rows[0]["worktree"], "/work/tree")
        self.assertIsNone(rows[0]["cost_estimate"])
        self.assertEqual(rows[0]["source"], "not measured")

    def test_task_without_model_is_inherit(self):
        self.fire({"tool_name": "Task", "tool_input": {"prompt": "x"}, "cwd": "/w"})
        self.assertEqual(self.rows()[0]["requested_model"], "inherit")

    def test_codex_bash_call_is_lane_codex_with_model_flag(self):
        self.fire(self.bash("codex exec -m codex-fixture-model 'review this'"))
        row = self.rows()[0]
        self.assertEqual(set(row), RECEIPT_KEYS)
        self.assertEqual((row["lane"], row["requested_model"], row["actual_model"]), ("codex", "codex-fixture-model", "UNKNOWN"))

    def test_cursor_and_review_lanes(self):
        self.fire(self.bash("FOO=1 agent --model=composer-2 -p hi && echo done"))
        self.fire(self.bash("python3 skills/pr-release-gate/scripts/independent_review.py --pr 5"))
        lanes_seen = [(r["lane"], r["requested_model"]) for r in self.rows()]
        self.assertEqual(lanes_seen, [("cursor", "composer-2"), ("review", "default")])

    def test_actual_model_read_from_output_when_named(self):
        self.fire(self.bash("codex exec hi", {"stdout": "header\nmodel: codex-fixture-model\nrest", "stderr": ""}))
        self.assertEqual(self.rows()[0]["actual_model"], "codex-fixture-model")

    def test_words_that_only_mention_codex_make_no_row(self):
        for cmd in ("echo codex", "cat /Users/x/.codex/config.toml", "ls ~/codex", "grep -r agent .",
                    "git log --oneline", "echo hi # codex exec", "codex login status"):
            self.fire(self.bash(cmd))
        self.assertEqual(self.rows(), [])

    def test_other_tools_make_no_row(self):
        self.fire({"tool_name": "Read", "tool_input": {"file_path": "/x"}, "cwd": "/w"})
        self.assertEqual(self.rows(), [])

    def test_malformed_json_exits_0_silently_and_logs_error_row(self):
        self.fire(None, raw="{not json")
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), {"time", "kind", "detail"})
        self.assertEqual(rows[0]["kind"], "receipt_hook_error")
        self.assertEqual(rows[0]["detail"], "JSONDecodeError")

    def test_non_object_json_is_an_error_row_too(self):
        self.fire(None, raw="[1, 2]")
        self.assertEqual(self.rows()[0]["kind"], "receipt_hook_error")

    def test_unwritable_receipts_path_still_exits_0_silently(self):
        blocker = Path(self._tmp.name) / "file"
        blocker.write_text("x", encoding="utf-8")
        self.path = blocker / "child" / "r.jsonl"  # parent is a file: cannot be created
        self.fire({"tool_name": "Agent", "tool_input": {}, "cwd": "/w"})

    def test_command_prompt_and_output_text_never_stored(self):
        marker = "SECRET-MARKER-123"
        self.fire(self.bash(f"codex exec -m gpt-5 'token {marker}'", {"stdout": f"model: gpt-5\n{marker}", "stderr": marker}))
        self.fire({"tool_name": "Agent", "tool_input": {"prompt": marker, "description": marker, "model": "opus"},
                   "cwd": "/w", "tool_response": {"content": marker}})
        self.fire(self.bash(f"codex exec --model {marker}"))
        self.assertTrue(self.rows())
        self.assertNotIn(marker, self.path.read_text(encoding="utf-8"))

    def test_differing_models_also_write_a_substitution_row(self):
        self.fire({"tool_name": "Agent", "tool_input": {"model": "opus"}, "cwd": "/w",
                   "tool_response": {"model": "claude-sonnet-5-5"}})
        kinds = [r.get("kind") for r in self.rows()]
        self.assertEqual(kinds.count("model_substitution"), 1)
        sub = [r for r in self.rows() if r.get("kind") == "model_substitution"][0]
        self.assertEqual((sub["requested_model"], sub["actual_model"]), ("opus", "claude-sonnet-5-5"))

    def test_alias_matching_the_full_id_is_not_a_substitution(self):
        self.fire({"tool_name": "Agent", "tool_input": {"model": "opus"}, "cwd": "/w",
                   "tool_response": {"model": "claude-opus-5-5"}})
        self.assertEqual([r.get("kind") for r in self.rows()], [None])


class OpsCorrectness(unittest.TestCase):
    def test_future_fleet_timestamp_alerts_with_clock_skew_allowance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for seconds, alert in ((86400, True), (300, False), (301, True)):
                with self.subTest(seconds=seconds):
                    seen = (T0 + timedelta(seconds=seconds)).isoformat()
                    fleet_probe.stamp(root, "host", {"machines": [
                        {"host": "host", "status": "online", "last_seen": seen}]}, T0)
                    check = tick.watchdog(root / "fleet-heartbeat.txt", root / "ledger.md",
                                          root, T0, {})
                    self.assertEqual(check["alert"], alert)
                    if alert:
                        self.assertEqual(check["alert_kind"], "future_timestamp")
                        self.assertLess(check["heartbeat_age_seconds"], 0)

    def test_api_check_rejects_multiline_banned_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            planted = Path(tmp) / "planted.py"
            for host in ("openrouter.ai/api/v1", "OPENROUTER.AI/api/v1"):
                with self.subTest(host=host):
                    planted.write_text('urlopen("https://" +\n    "' + host + '")\n',
                                       encoding="utf-8")
                    done = subprocess.run([sys.executable, "-B", str(OPS / "check_no_api_lane_probe.py"),
                                           "--root", tmp], capture_output=True, text=True)
                    self.assertEqual(done.returncode, 1, done.stdout)
                    self.assertIn("planted.py", done.stdout)

    def test_checks_reject_unreadable_utf8_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "invalid.py").write_bytes(b"\xff\xfe")
            for script in ("check_no_api_lane_probe.py", "check_no_emoji.py"):
                with self.subTest(script=script):
                    done = subprocess.run([sys.executable, "-B", str(OPS / script), "--root", tmp],
                                          capture_output=True, text=True)
                    self.assertEqual(done.returncode, 1, done.stdout)
                    self.assertIn("invalid.py", done.stdout)
                    self.assertIn("unreadable file", done.stdout)

    def test_concurrent_json_writers_use_distinct_temporary_files(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        for writer in ("tick", "sync_status", "mixed"):
            with self.subTest(writer=writer), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "status.json"
                barrier = Barrier(2)
                real_replace = os.replace
                sources = []

                def replace(source, target):
                    # Force the FIRST rename of each writer to collide. A Windows retry
                    # of the same source (atomic_io.replace) must not wait for a partner
                    # that has already finished.
                    first = Path(source) not in sources
                    sources.append(Path(source))
                    if first:
                        barrier.wait(timeout=10)
                    real_replace(source, target)

                def write(index):
                    if writer == "tick" or (writer == "mixed" and index == 0):
                        tick.atomic(path, json.dumps({"writer": index}))
                    else:
                        sync_status.record(path, "ok", str(index), now=T0)
                    return json.loads(atomic_io.read_text(path))

                with mock.patch.object(os, "replace", side_effect=replace):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        futures = [pool.submit(write, i) for i in range(2)]
                        results = [future.result(timeout=15) for future in futures]
                self.assertTrue(all(isinstance(result, dict) for result in results))
                self.assertIsInstance(json.loads(path.read_text(encoding="utf-8")), dict)
                self.assertEqual(len(set(sources)), 2)
                self.assertTrue(all(source.parent == path.parent for source in sources))
                self.assertEqual(list(Path(tmp).iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
