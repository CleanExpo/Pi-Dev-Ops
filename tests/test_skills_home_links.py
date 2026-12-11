"""Library skills name their own files as ~/.claude/skills/<name>/...; the image links every shipped
skill there (scripts/link_skills_home.sh, run by the Dockerfile), so those paths resolve.
Review round 2 P1-LIBRARY-SKILL-ABSOLUTE-PATHS."""
import re
import subprocess
from pathlib import Path
import pytest

pytestmark = pytest.mark.library_scan

ROOT = Path(__file__).resolve().parents[1]
COPY = ROOT / "skills-library" / "skills"
REF = re.compile(r"(?:~|\$HOME|\$\{HOME\})/\.claude/skills/([A-Za-z0-9._-]+)(/[A-Za-z0-9._/{}<>*-]*)?")


def _link(tmp_path):
    home = tmp_path / "skills"
    subprocess.run(["sh", str(ROOT / "scripts" / "link_skills_home.sh"), str(home), str(ROOT)], check=True)
    return home


def _is_test_code(rel: Path) -> bool:
    """Test code quotes paths as fixtures. It is a file pytest collects (test_*.py, *_test.py),
    wherever it sits (the library keeps many beside their scripts), or anything under tests/."""
    return "tests" in rel.parts or re.fullmatch(r"test_.*\.py|.*_test\.py", rel.name) is not None


def _needs_to_exist(name: str, rest: str, rel: Path) -> bool:
    """Placeholders (<domain>), files a skill writes at run time (seo/output/, .env) and paths quoted
    inside a skill's test code are not files the image must carry."""
    return not (re.search(r"[<>{}*]", rest) or rest.endswith("/.env") or "/output/" in rest
                or _is_test_code(rel))


def _missing(copy: Path, home: Path, shadowed: set[str]) -> tuple[int, list[str]]:
    """(paths checked, paths that do not resolve under home) over every file in copy."""
    checked, missing = 0, []
    for source in copy.rglob("*"):
        rel = source.relative_to(copy)
        if not source.is_file() or rel.parts[0] in shadowed:
            continue
        try:
            text = source.read_text("utf-8")
        except UnicodeDecodeError:
            continue
        for m in REF.finditer(text):
            # A path ending a sentence ("...skills/done-harness. Point") must not keep the full stop.
            name, rest = m.group(1).rstrip("."), (m.group(2) or "").rstrip(".")
            if not _needs_to_exist(name, rest, rel):
                continue
            checked += 1
            if not (home / name / rest.lstrip("/")).exists():
                missing.append(f"{rel.as_posix()} -> {name}{rest}")
    return checked, missing


def test_every_path_a_library_skill_names_resolves_in_the_image(tmp_path):
    """Checked for the copies that load: a library skill that also has a skills/ copy is shadowed
    by it (the loader and the links both prefer skills/), so its library text is never read."""
    home = _link(tmp_path)
    checked, missing = _missing(COPY, home, {p.name for p in (ROOT / "skills").iterdir()})
    assert checked > 100 and missing == []


def _fixture_copy(tmp_path, files: dict[str, str]) -> Path:
    copy = tmp_path / "copy"
    for rel, text in files.items():
        (copy / rel).parent.mkdir(parents=True, exist_ok=True)
        (copy / rel).write_text(text)
    return copy


GONE = "python3 ~/.claude/skills/x/scripts/gone.py\n"


def test_a_missing_path_in_skill_code_still_fails(tmp_path):
    """Positive control: a non-test script and Markdown naming a missing file are still reported."""
    copy = _fixture_copy(tmp_path, {"x/SKILL.md": GONE, "x/scripts/helper.py": GONE, "x/scripts/test_notes.md": GONE})
    _, missing = _missing(copy, copy, set())
    assert sorted(missing) == ["x/SKILL.md -> x/scripts/gone.py", "x/scripts/helper.py -> x/scripts/gone.py",
                               "x/scripts/test_notes.md -> x/scripts/gone.py"]


def test_a_missing_path_quoted_in_test_code_is_skipped(tmp_path):
    copy = _fixture_copy(tmp_path, {"x/scripts/test_home_form.py": GONE, "x/install/setup_test.py": GONE,
                                    "x/tests/fixture.py": GONE, "x/scripts/helper.py": "# no path\n"})
    assert _missing(copy, copy, set()) == (0, [])


def test_a_skill_in_both_places_links_to_this_repos_copy(tmp_path):
    home = _link(tmp_path)
    both = sorted({p.name for p in COPY.iterdir()} & {p.name for p in (ROOT / "skills").iterdir()})
    assert both, "no overlap to check"
    for name in both:
        assert (home / name).resolve() == (ROOT / "skills" / name).resolve()
    assert (home / "ceo-board").resolve() == (COPY / "ceo-board").resolve()


def test_the_script_refuses_a_symlinked_source_or_a_real_entry_in_the_way(tmp_path):
    """Review round 5 P1-LINK-SKILL-SYMLINK-ESCAPES-REPO: skills/bad -> outside/ was linked into
    the skills home, so the image exposed a directory outside both skill roots."""
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "skills-library" / "skills" / "good").mkdir(parents=True)
    (root / "skills").mkdir()
    outside.mkdir()
    (root / "skills" / "bad").symlink_to(outside, target_is_directory=True)
    script = str(ROOT / "scripts" / "link_skills_home.sh")
    run = subprocess.run(["sh", script, str(tmp_path / "home"), str(root)], capture_output=True, text=True)
    assert run.returncode != 0 and "symlink" in run.stderr and not (tmp_path / "home" / "bad").exists()
    (root / "skills" / "bad").unlink()
    (tmp_path / "home2" / "good").mkdir(parents=True)
    run = subprocess.run(["sh", script, str(tmp_path / "home2"), str(root)], capture_output=True, text=True)
    assert run.returncode != 0 and "already there" in run.stderr
    assert not (tmp_path / "home2" / "good" / "good").exists()


def test_the_image_runs_the_link_script_after_copying_both_trees():
    lines = (ROOT / "Dockerfile").read_text().splitlines()
    run = next(i for i, ln in enumerate(lines) if "scripts/link_skills_home.sh /home/pidev/.claude/skills" in ln)
    for copied in ("COPY skills/ ", "COPY skills-library/ ", "COPY scripts/ "):
        assert any(ln.startswith(copied) for ln in lines[:run])
