"""UNI-3562: real Git fixtures prove runtime state never edits product truth."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import donectl


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="done-runtime-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve() / "repo"
        self.repo.mkdir()
        self.cache_home = str(Path(self.temp.name) / "cache-home")
        real_expanduser = os.path.expanduser
        resolver = mock.patch.object(donectl.os.path, "expanduser", side_effect=(
            lambda value: self.cache_home if value == "~" else real_expanduser(value)))
        resolver.start()
        self.addCleanup(resolver.stop)
        self.previous = Path.cwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, self.previous)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Synthetic Test")
        self.git("config", "user.email", "fixture@example.test")
        (self.repo / "product.txt").write_text("fixture\n")
        self.commit("fixture")
        out, rc = donectl.init()
        self.assertEqual(rc, 0, out)
        out, rc = donectl.start("prove runtime separation")
        self.assertEqual(rc, 0, out)
        self.wdir = Path(out["contract_path"]).parent
        contract = json.loads((self.wdir / "contract.json").read_text())
        contract["criteria"] = [{"id": "C1", "text": "synthetic check", "recipe": "echo runtime-proof", "required": True}]
        (self.wdir / "contract.json").write_text(json.dumps(contract))
        out, rc = donectl.lock()
        self.assertEqual(rc, 0, out)
        # A deployed old checkout can still carry tracked state and notes.
        (self.wdir / "state.json").write_text(json.dumps(donectl._fresh_state()))
        (self.wdir / "notes.jsonl").write_text('{"text":"legacy fixture"}\n')
        self.commit("locked contracts and legacy bookkeeping")
        self.original = {p: p.read_bytes() for p in self.wdir.iterdir() if p.is_file()}

    def git(self, *args, repo=None):
        result = subprocess.run(["git", "-C", str(repo or self.repo), *args],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=20, check=True)
        return result.stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def require_runtime(self):
        self.assertTrue(callable(getattr(donectl, "_state_path", None)),
                        "runtime state must have a worktree-local path")
        return Path(donectl._state_path(str(self.wdir)))

    def fresh(self, *args, repo=None):
        # Keep legacy cache/lock paths inside this fixture without changing HOME.
        script = ("import os,sys;sys.path.insert(0,sys.argv[1]);import donectl;"
                  "original=os.path.expanduser;target=sys.argv[2];"
                  "os.path.expanduser=lambda p:target if p=='~' else original(p);"
                  "raise SystemExit(donectl.main(['donectl']+sys.argv[3:]))")
        result = subprocess.run([sys.executable, "-B", "-c", script,
                                 str(Path(donectl.__file__).resolve().parent), self.cache_home, *args],
                                cwd=repo or self.repo, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30)
        self.assertNotIn("Traceback", result.stderr, result.stderr)
        self.assertTrue(result.stdout, result.stderr)
        return json.loads(result.stdout), result.returncode

    def assert_legacy_untouched(self):
        for path, content in self.original.items():
            self.assertEqual(path.read_bytes(), content, str(path))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def passing(self):
        self.require_runtime()  # The old implementation must not write outside this fixture.
        out, rc = donectl.verify()
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["verification_status"], "PASS", out)
        return out

    def test_status_refresh_note_leave_tracked_bookkeeping_byte_identical(self):
        self.assertEqual(donectl.status()["contract_status"], "LOCKED")
        out, rc = donectl.refresh()
        self.assertEqual(rc, 0, out)
        out, rc = donectl.note("synthetic runtime note")
        self.assertEqual(rc, 0, out)
        self.assert_legacy_untouched()

    def test_full_verify_preserves_clean_git_tree_and_immutable_runs(self):
        first = self.passing()
        state_path = self.require_runtime()
        git_dir = Path(donectl.identity()["git_dir"])
        self.assertTrue(state_path.is_relative_to(git_dir / "donectl-runtime"))
        self.assertFalse(state_path.is_relative_to(self.wdir))
        self.assertTrue(state_path.is_file())
        first_log = Path(first["matrix"][0]["output_log"])
        original = first_log.read_bytes()
        self.assertFalse(first_log.is_relative_to(self.repo))
        records = {p: p.read_bytes() for p in (state_path.parent / "records").glob("*.json")}
        self.assertTrue(records, "verification must retain an immutable record")
        self.passing()
        self.assertEqual(first_log.read_bytes(), original)
        for path, content in records.items():
            self.assertEqual(path.read_bytes(), content, str(path))
        replay, rc = self.fresh("resume")
        self.assertEqual(rc, 0, replay)
        self.assertTrue(replay["replayable"], replay)
        self.assert_legacy_untouched()

    def test_legacy_tracked_pass_is_not_replayed_without_fresh_verification(self):
        head = self.git("rev-parse", "HEAD")
        legacy = donectl._fresh_state()
        legacy.update(verification_status="PASS", criterion_evidence="PROVEN", verified_head=head,
                      last_verify={"head": head, "matrix": [{"id": "C1", "evidence": "PROVEN"}]})
        (self.wdir / "state.json").write_text(json.dumps(legacy))
        replay, rc = self.fresh("resume")
        self.assertEqual(rc, 0, replay)
        self.assertFalse(replay["replayable"], replay)
        self.assertNotEqual(replay["state"]["verification_status"], "PASS")

    def test_copied_work_id_uses_distinct_worktree_runtime(self):
        self.passing()
        first_path = self.require_runtime()
        other = Path(self.temp.name) / "other"
        self.git("worktree", "add", "-q", "-b", "other", str(other))
        other_wdir = other / self.wdir.relative_to(self.repo)
        second_path = Path(donectl._state_path(str(other_wdir)))
        self.assertNotEqual(first_path, second_path)
        self.assertFalse(donectl._read_state(str(other_wdir)).get("verified_head"))
        self.assertEqual((other_wdir / "contract.json").read_bytes(), self.original[self.wdir / "contract.json"])

    def test_missing_and_corrupt_output_logs_prevent_pass_replay(self):
        result = self.passing()
        Path(result["matrix"][0]["output_log"]).unlink()
        replay, _ = self.fresh("resume")
        self.assertFalse(replay["replayable"], replay)
        self.assertNotEqual(replay["state"]["verification_status"], "PASS")
        result = self.passing()
        Path(result["matrix"][0]["output_log"]).write_text("corrupt fixture bytes")
        replay, _ = self.fresh("resume")
        self.assertFalse(replay["replayable"], replay)
        self.assertNotEqual(replay["state"]["verification_status"], "PASS")

    def test_unwritable_runtime_never_returns_or_replays_pass(self):
        self.passing()
        runtime = Path(donectl._runtime_dir(str(self.wdir)))
        shutil.rmtree(runtime)
        runtime.write_text("fixture blocks directory creation")
        result, rc = donectl.verify()
        self.assertNotEqual(rc, 0, result)
        self.assertNotEqual(result.get("verification_status"), "PASS")
        replay, _ = self.fresh("resume")
        self.assertFalse(replay["replayable"], replay)
        self.assertNotEqual(replay["state"]["verification_status"], "PASS")

    def test_failed_partial_withdraws_pass_across_process_restart(self):
        self.passing()
        with mock.patch.object(donectl, "_run", return_value=(1, "synthetic failing check")):
            result, rc = donectl.verify(only=["C1"])
        self.assertNotEqual(rc, 0, result)
        self.assertEqual(result["verification_status"], "PARTIAL")
        replay, _ = self.fresh("resume")
        self.assertFalse(replay["replayable"], replay)
        self.assertNotEqual(replay["state"]["verification_status"], "PASS")
        self.assert_legacy_untouched()

    def test_missing_output_persistence_is_unproven_not_pass(self):
        self.require_runtime()
        with mock.patch.object(donectl, "_evidence_log", return_value=None):
            result, rc = donectl.verify()
        self.assertNotEqual(rc, 0, result)
        self.assertNotEqual(result["verification_status"], "PASS")
        self.assertTrue(any(row["evidence"] == "UNPROVEN" for row in result["matrix"]))
        replay, _ = self.fresh("resume")
        self.assertFalse(replay["replayable"], replay)

    def assert_runtime_corruption_is_not_replayed(self, kind):
        self.passing()
        pointer = self.require_runtime()
        record_id = json.loads(pointer.read_text())["record_digest"]
        record = pointer.parent / "records" / (record_id + ".json")
        target = (pointer.parent.parent / "latest.json" if kind.endswith("latest")
                  else pointer if kind.endswith("pointer") else record)
        if kind.startswith("missing"):
            target.unlink()
        else:
            target.write_text('{"corrupt":"synthetic fixture"}')
        replay, rc = self.fresh("resume")
        self.assertEqual(rc, 0, replay)
        self.assertFalse(replay["replayable"], replay)
        self.assertNotEqual(replay["state"]["verification_status"], "PASS")
        result, rc = self.fresh("integrity")
        self.assertNotEqual(rc, 0, result)
        self.assertNotEqual(result.get("integrity"), "VALID", result)
        self.assert_legacy_untouched()

    def test_missing_runtime_pointer_fails_closed(self):
        self.assert_runtime_corruption_is_not_replayed("missing-pointer")

    def test_corrupt_runtime_pointer_fails_closed(self):
        self.assert_runtime_corruption_is_not_replayed("corrupt-pointer")

    def test_missing_immutable_record_fails_closed(self):
        self.assert_runtime_corruption_is_not_replayed("missing-record")

    def test_corrupt_immutable_record_fails_closed(self):
        self.assert_runtime_corruption_is_not_replayed("corrupt-record")

    def test_missing_work_latest_pointer_fails_closed(self):
        self.assert_runtime_corruption_is_not_replayed("missing-latest")

    def test_corrupt_work_latest_pointer_fails_closed(self):
        self.assert_runtime_corruption_is_not_replayed("corrupt-latest")

    def assert_valid_digest_malformed_proof_fails_closed(self, malformed):
        self.passing()
        state = donectl._read_state(str(self.wdir))
        self.assertEqual(state["verification_status"], "PASS")
        if malformed == "last_verify":
            state["last_verify"] = []
        elif malformed == "matrix":
            state["last_verify"]["matrix"] = [None]
        elif malformed == "head":
            state["verified_head"] = {"invalid": "synthetic"}
            state["last_verify"]["head"] = state["verified_head"]
        elif malformed == "not_run_last_verify":
            state = donectl._fresh_state()
            state["last_verify"] = ["synthetic malformed proof"]
        # Publish using the native writer: integrity hashes are valid, the
        # proof's structure is not. Readers must validate both independently.
        donectl._write_state(str(self.wdir), state)
        for command in ("status", "resume", "explain"):
            with self.subTest(command=command):
                result, rc = self.fresh(command)
                self.assertEqual(rc, 0, result)
                view = result if command == "status" else result["state"]
                self.assertNotEqual(view["verification_status"], "PASS")
                if command == "resume":
                    self.assertFalse(result["replayable"], result)
        recovered, rc = self.fresh("verify")
        self.assertEqual(rc, 0, recovered)
        self.assertEqual(recovered["verification_status"], "PASS")
        replay, _ = self.fresh("resume")
        self.assertTrue(replay["replayable"], replay)
        self.assert_legacy_untouched()

    def test_valid_digest_malformed_last_verify_fails_closed_and_recovers(self):
        self.assert_valid_digest_malformed_proof_fails_closed("last_verify")

    def test_valid_digest_malformed_matrix_fails_closed_and_recovers(self):
        self.assert_valid_digest_malformed_proof_fails_closed("matrix")

    def test_valid_digest_object_head_fails_closed_and_recovers(self):
        self.assert_valid_digest_malformed_proof_fails_closed("head")

    def test_not_run_nonempty_list_last_verify_fails_closed_and_recovers(self):
        self.assert_valid_digest_malformed_proof_fails_closed("not_run_last_verify")

    def test_never_verified_locked_integrity_remains_valid(self):
        result, rc = self.fresh("integrity")
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["integrity"], "VALID", result)
        self.assert_legacy_untouched()

    def test_missing_output_log_invalidates_integrity(self):
        result = self.passing()
        Path(result["matrix"][0]["output_log"]).unlink()
        result, rc = self.fresh("integrity")
        self.assertNotEqual(rc, 0, result)
        self.assertNotEqual(result.get("integrity"), "VALID", result)

    def test_semantically_invalid_hashed_proof_never_replays_pass(self):
        for malformed in ("exit_code", "alien_id", "recipe", "missing", "duplicate"):
            with self.subTest(malformed=malformed):
                self.passing()
                state = donectl._read_state(str(self.wdir))
                matrix = state["last_verify"]["matrix"]
                if malformed == "exit_code":
                    matrix[0]["exit_code"] = 1
                elif malformed == "alien_id":
                    matrix[0]["id"] = "NOT_IN_CONTRACT"
                elif malformed == "recipe":
                    matrix[0]["recipe"] = "false"
                elif malformed == "missing":
                    matrix.clear()
                else:
                    matrix.append(dict(matrix[0]))
                donectl._write_state(str(self.wdir), state)
                for command in ("status", "resume"):
                    with self.subTest(command=command):
                        result, rc = self.fresh(command)
                        self.assertEqual(rc, 0, result)
                        view = result if command == "status" else result["state"]
                        self.assertNotEqual(view["verification_status"], "PASS", result)
                        if command == "resume":
                            self.assertFalse(result["replayable"], result)
                recovered, rc = self.fresh("verify")
                self.assertEqual(rc, 0, recovered)
                self.assertEqual(recovered["verification_status"], "PASS")
        self.assert_legacy_untouched()

    def test_blocked_runtime_refresh_and_note_return_structured_errors(self):
        self.passing()
        runtime = Path(donectl._runtime_dir(str(self.wdir)))
        shutil.rmtree(runtime)
        runtime.write_text("fixture blocks directory creation")
        for command in (("refresh",), ("note", "synthetic blocked note")):
            with self.subTest(command=command[0]):
                result, rc = self.fresh(*command)
                self.assertNotEqual(rc, 0, result)
                self.assertIsInstance(result, dict)
                self.assertNotEqual(result.get("verification_status"), "PASS", result)
        self.assert_legacy_untouched()


if __name__ == "__main__":
    unittest.main()
