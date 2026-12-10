"""sync keeps a new lock only when every library_scan test passes (UNI-3842).

The suite runner (scripts/library_scan_suite.py) must list every failure, never pass on a run
that collected nothing, and sync must restore the old lock when the suite fails, so `check`
then fails on the manifest/lock mismatch instead of a half-verified copy looking clean."""
import subprocess

import pytest

from scripts import library_scan_suite
from scripts import sync_skills_library as sync
from tests.test_skills_library_sync import _check, _commit, held_back, layout, library  # noqa: F401 (fixtures)

pytestmark = pytest.mark.library_scan


def _repo(tmp_path, tests: dict[str, str]):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "evals").mkdir()
    (root / "skills-library").mkdir()
    (root / "skills-library" / "x.md").write_text("x\n")
    (root / "skills-library.lock").write_text("0" * 40 + "\n")  # sync writes it before the suite runs
    for name, body in tests.items():
        (root / "tests" / name).write_text(body)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


MARKED = "import pytest\npytestmark = pytest.mark.library_scan\n"


def test_the_runner_lists_every_failing_marked_test(tmp_path):
    root = _repo(tmp_path, {"test_a.py": MARKED + "def test_one():\n    assert False\n",
                            "test_b.py": MARKED + "def test_two():\n    assert False\n"})
    failures = library_scan_suite.run(root)
    assert len(failures) == 2 and all(f.startswith("FAILED tests/test_") for f in failures), failures


def test_the_runner_passes_a_green_suite_and_skips_unmarked_tests(tmp_path):
    root = _repo(tmp_path, {"test_a.py": MARKED + "def test_one():\n    assert True\n",
                            "test_b.py": "def test_unmarked():\n    assert False\n"})
    assert library_scan_suite.run(root) == []


def test_a_run_that_collects_nothing_is_a_failure_not_a_pass(tmp_path):
    root = _repo(tmp_path, {"test_b.py": "def test_unmarked():\n    assert True\n"})
    failures = library_scan_suite.run(root)
    assert len(failures) == 1 and "exited 5" in failures[0], failures


def test_the_runner_stages_the_copy_so_ls_files_sees_new_files(tmp_path):
    root = _repo(tmp_path, {"test_a.py": MARKED + "def test_one():\n    assert True\n"})
    library_scan_suite.run(root)
    tracked = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True).stdout
    assert "skills-library/x.md" in tracked


def test_a_failing_suite_restores_the_old_lock_and_check_fails(layout):
    old = layout["lock"].read_text("utf-8")
    (layout["library"] / "skills" / "alpha" / "SKILL.md").write_text(
        (layout["library"] / "skills" / "alpha" / "SKILL.md").read_text() + "\nChanged.\n")
    with pytest.raises(ValueError, match="library_scan suite:\nFAILED tests/test_x.py::test_y"):
        sync.sync(layout["library"], _commit(layout["library"]), dest=layout["dest"], lock=layout["lock"],
                  verify=lambda: ["FAILED tests/test_x.py::test_y"])
    assert layout["lock"].read_text("utf-8") == old
    assert any("MANIFEST.json was synced at" in p for p in _check(layout))


def test_a_passing_suite_keeps_the_new_lock(layout):
    sha = _commit(layout["library"])
    sync.sync(layout["library"], sha, dest=layout["dest"], lock=layout["lock"], verify=lambda: [])
    assert layout["lock"].read_text("utf-8").strip() == sha
