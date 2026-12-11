"""Every test that reads the skills-library copy carries the library_scan marker (UNI-3842).

`scripts/sync_skills_library.py sync` runs `pytest -m library_scan tests evals` on a freshly
synced copy and keeps the new lock only if that suite passes (scripts/library_scan_suite.py).
A test that reads the copy but is not marked would first fail in the release receipt, one
receipt at a time, which is how the 71630ba8 re-sync went. A test reads the copy when its code
names it (skills-library, skills_library) or lists the tracked tree (git ls-files), which holds
the copy. Code means names and string literals the parser sees: a comment or a docstring that
mentions the copy is prose, not a read. Marking a test that only seems to read the copy costs a
few seconds of sync time; leaving one out is the defect this guard stops."""
import ast
import io
import re
import subprocess
import tokenize
from pathlib import Path

import pytest

pytestmark = pytest.mark.library_scan

ROOT = Path(__file__).resolve().parents[1]
READS_COPY = re.compile(r"skills-library|skills_library|ls-files")
MARKED = re.compile(r"pytest\.mark\.library_scan\b")
# Python 3.12+ splits an f-string into tokens; its literal text is FSTRING_MIDDLE.
CODE_TOKENS = {tokenize.NAME, tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
DOC_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _docstring_starts(source: str) -> set[tuple[int, int]]:
    """(line, column) where each module, class or function docstring starts."""
    starts = set()
    for node in ast.walk(ast.parse(source)):
        first = node.body[0] if isinstance(node, DOC_OWNERS) and node.body else None
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            starts.add((first.lineno, first.col_offset))
    return starts


def reads_copy(source: str) -> bool:
    """True when a name or string literal in code, not a comment or docstring, names the copy."""
    docs = _docstring_starts(source)
    return any(tok.type in CODE_TOKENS and tok.start not in docs and READS_COPY.search(tok.string)
               for tok in tokenize.generate_tokens(io.StringIO(source).readline))


def unmarked(paths: list[Path]) -> list[str]:
    out = []
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="replace")
        if reads_copy(text) and not MARKED.search(text):
            out.append(str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path))
    return out


def test_files() -> list[Path]:
    names = subprocess.run(["git", "ls-files", "--", "tests", "evals"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / n for n in names if Path(n).name.startswith("test_") and n.endswith(".py")]


test_files.__test__ = False  # a helper, not a test


def test_every_test_that_reads_the_copy_is_marked():
    files = test_files()
    reading = [p for p in files if reads_copy(p.read_text(encoding="utf-8", errors="replace"))]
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


def test_guard_ignores_a_test_that_names_the_copy_only_in_a_comment(tmp_path):
    planted = tmp_path / "test_planted.py"
    planted.write_text("# a plugin's skills-library copy is not read here\nX = 1  # nor skills_library, nor ls-files\n")
    assert unmarked([planted]) == []


def test_guard_ignores_a_test_that_names_the_copy_only_in_a_docstring(tmp_path):
    planted = tmp_path / "test_planted.py"
    planted.write_text('"""A plain copy, under a plugin\'s skills-library, does not."""\n\n\n'
                       'class Case:\n    """skills_library is prose here."""\n\n'
                       '    def test_x(self):\n        """git ls-files is prose here too."""\n        assert True\n')
    assert unmarked([planted]) == []


def test_guard_flags_a_planted_test_that_reads_the_copy_through_a_path(tmp_path):
    """Positive control: a real path expression in code is a reader, after a docstring and a comment."""
    planted = tmp_path / "test_planted.py"
    planted.write_text('"""Nothing here."""\nfrom pathlib import Path\n# comment\n'
                       'ROOT = Path(__file__).parents[1]\nCOPY = ROOT / "skills-library" / "skills"\n')
    assert unmarked([planted]) == [str(planted)]


def test_every_marked_test_is_still_found_as_a_reader():
    marked = [p for p in test_files() if MARKED.search(p.read_text(encoding="utf-8", errors="replace"))]
    assert len(marked) >= 10, marked
    assert [str(p) for p in marked if not reads_copy(p.read_text(encoding="utf-8", errors="replace"))] == []


def test_guard_accepts_a_marked_reader(tmp_path):
    ok = tmp_path / "test_ok.py"
    ok.write_text('import pytest\npytestmark = pytest.mark.library_scan\nCOPY = "skills-library/skills"\n')
    assert unmarked([ok]) == []
