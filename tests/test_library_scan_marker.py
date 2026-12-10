"""Every test that reads the skills-library copy carries the library_scan marker (UNI-3842).

`scripts/sync_skills_library.py sync` runs `pytest -m library_scan tests evals` on a freshly
synced copy and keeps the new lock only if that suite passes (scripts/library_scan_suite.py).
A test that reads the copy but is not marked would first fail in the release receipt, one
receipt at a time, which is how the 71630ba8 re-sync went. A test reads the copy when it names
it (skills-library, skills_library) or lists the tracked tree (git ls-files), which holds the
copy. Marking a test that only seems to read the copy costs a few seconds of sync time; leaving
one out is the defect this guard stops."""
import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.library_scan

ROOT = Path(__file__).resolve().parents[1]
READS_COPY = re.compile(r"skills-library|skills_library|ls-files")
MARKED = re.compile(r"pytest\.mark\.library_scan\b")


def unmarked(paths: list[Path]) -> list[str]:
    out = []
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="replace")
        if READS_COPY.search(text) and not MARKED.search(text):
            out.append(str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path))
    return out


def test_files() -> list[Path]:
    names = subprocess.run(["git", "ls-files", "--", "tests", "evals"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / n for n in names if Path(n).name.startswith("test_") and n.endswith(".py")]


test_files.__test__ = False  # a helper, not a test


def test_every_test_that_reads_the_copy_is_marked():
    files = test_files()
    reading = [p for p in files if READS_COPY.search(p.read_text(encoding="utf-8", errors="replace"))]
    assert len(reading) >= 10, reading  # the scan sees the known readers; an empty list proves nothing
    assert unmarked(files) == []


def test_guard_flags_a_planted_test_that_lists_the_tree(tmp_path):
    planted = tmp_path / "test_planted.py"
    planted.write_text('import subprocess\nsubprocess.run(["git", "ls-files"])\n')
    assert unmarked([planted]) == [str(planted)]


def test_guard_flags_a_planted_test_that_names_the_copy(tmp_path):
    planted = tmp_path / "test_planted.py"
    planted.write_text('COPY = "skills-library/skills"\n')
    assert unmarked([planted]) == [str(planted)]


def test_guard_accepts_a_marked_reader(tmp_path):
    ok = tmp_path / "test_ok.py"
    ok.write_text('import pytest\npytestmark = pytest.mark.library_scan\nCOPY = "skills-library/skills"\n')
    assert unmarked([ok]) == []
