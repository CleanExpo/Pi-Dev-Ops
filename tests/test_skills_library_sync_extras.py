"""Shared folders, loader precedence and routing in the skills library copy."""
import json

import pytest

from src.tao import skills as tao_skills
from tests.test_skills_library_sync import (  # noqa: F401 (fixtures)
    _check, _resync, _skill, held_back, hook_copy, layout, library)

pytestmark = pytest.mark.library_scan


def test_a_shared_folder_that_is_also_a_library_skill_is_copied_and_clean(layout):  # noqa: F811 (fixture)
    """Library bb57abf2 made `library` (a shared _EXTRAS folder) a home=library skill too. The
    check excluded every _EXTRAS name from the copied set, so it reported the copied skill as
    'home=library but not copied: library'."""
    lib = layout["library"] / "skills"
    (lib / "library" / "SKILL.md").write_text("---\nname: library\ndescription: Routes connections.\n---\nBody.\n")
    homes = json.loads((lib / "HOMES.json").read_text())
    homes["homes"]["library"] = "library"
    (lib / "HOMES.json").write_text(json.dumps(homes))
    _resync(layout)
    assert (layout["dest"] / "library" / "SKILL.md").is_file()
    assert _check(layout) == []
    (layout["dest"] / "library" / "SKILL.md").write_text("---\nname: other\ndescription: x\n---\n")
    assert any("library" in p for p in _check(layout))


def test_the_loader_reads_both_and_the_pdo_copy_wins(tmp_path, monkeypatch):
    _skill(tmp_path / "skills", "shared", body="PDO copy.")
    _skill(tmp_path / "skills", "pdo-only")
    _skill(tmp_path / "skills-library" / "skills", "shared", body="Library copy.")
    _skill(tmp_path / "skills-library" / "skills", "lib-only")
    monkeypatch.setattr(tao_skills, "_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(tao_skills, "_SKILLS_CACHE", None)
    loaded = tao_skills.load_all_skills()
    assert sorted(loaded) == ["lib-only", "pdo-only", "shared"]
    assert loaded["shared"]["body"] == "PDO copy."
    monkeypatch.setattr(tao_skills, "_SKILLS_CACHE", None)
    assert sorted(tao_skills.load_all_skills(str(tmp_path / "skills"))) == ["pdo-only", "shared"]


def test_mission_control_now_sees_the_library():
    """Real tree: library-only skills load; every PDO skill still loads from skills/."""
    tao_skills.invalidate_cache()
    try:
        loaded = tao_skills.load_all_skills()
        assert "nexus-recall" in loaded and "skills-library" in loaded["nexus-recall"]["path"]
        assert "/skills-library/" not in loaded["spm"]["path"]
    finally:
        tao_skills.invalidate_cache()


def test_a_routed_library_skill_can_reach_the_files_its_body_names(monkeypatch, tmp_path):
    """Review round 1 P1-DEPENDENT-FILES-OMITTED: "board review" pins ceo-board, whose body names
    references/board-members.md. The loaded context names the skill's folder, and the file is there.
    (It was shipyard until round 2 held that skill back; see .github/skills-library-held-back.txt.)"""
    import re
    from pathlib import Path

    from app.server import skill_routing

    monkeypatch.setenv("SKILL_ROUTER", "on")
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr(skill_routing, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(skill_routing, "_CATALOGUE", None)
    monkeypatch.setattr(skill_routing, "_PINS", None)
    tao_skills.invalidate_cache()
    context = skill_routing.skill_context("board review", "feature")
    assert "### Skill: ceo-board" in context
    folder = re.search(r"This skill's files are in (.+?); paths", context).group(1)
    assert "references/board-members.md" in context
    assert (Path(folder) / "references" / "board-members.md").is_file()


def test_caches_a_run_leaves_do_not_make_the_copy_unclean(hook_copy):  # noqa: F811 (fixture)
    """Release review 15/12/2026: importing a copied installer wrote hooks/lib/__pycache__, and check
    reported 'not a Python helper' for the .pyc. sync never copies caches, so check must ignore them,
    in the helper tree and in skill folders alike; any other stray file is still reported."""
    root = hook_copy["dest"].parent
    for cache in ("hooks/lib/__pycache__/hook_entry.cpython-311.pyc", "skills/alpha/__pycache__/install.cpython-311.pyc"):
        (root / cache).parent.mkdir(parents=True, exist_ok=True)
        (root / cache).write_bytes(b"\0")
    assert _check(hook_copy) == []
    (root / "hooks/lib/notes.txt").write_text("stray")
    assert "not a Python helper: hooks/lib/notes.txt" in _check(hook_copy)


def test_sync_only_copies_reachable_non_test_helpers(hook_copy):  # noqa: F811
    lib = hook_copy["library"]
    hooks = lib / "hooks/lib"
    (hooks / "test_entry.py").write_text("import missing_fixture\n")
    (hooks / "unused.py").write_text("import missing_installer\n")
    (hooks / "notes.md").write_text("Notes")
    (hooks / "nested").mkdir()
    (hooks / "nested/helper.py").write_text("pass\n")
    (lib / "skills/vendored/run.py").write_text("import unused\n")
    (lib / "skills/alpha/test_alpha.py").write_text("import test_entry\n")
    _resync(hook_copy)
    root = hook_copy["dest"].parent
    assert sorted(p.name for p in (root / "hooks/lib").iterdir()) == ["hook_entry.py", "other_helper.py"]
    manifest = json.loads((root / "MANIFEST.json").read_text())
    assert manifest["hook_helpers_available"] == ["hook_entry", "other_helper", "unused"]
    assert _check(hook_copy) == []
    (root / "skills/alpha/test_alpha.py").write_text("import unused\n")
    assert "alpha/test_alpha.py:1: missing hooks/lib/unused.py" in _check(hook_copy)


def test_sync_follows_sibling_imports_and_check_names_the_importer(hook_copy):  # noqa: F811
    lib = hook_copy["library"]
    (lib / "skills/alpha/test_alpha.py").write_text("import a as first\n")
    (lib / "hooks/lib/a.py").write_text("def load():\n    from b import value\n")
    (lib / "hooks/lib/b.py").write_text("import a\nvalue = 1\n")
    _resync(hook_copy)
    hooks = hook_copy["dest"].parent / "hooks/lib"
    assert (hooks / "a.py").is_file() and (hooks / "b.py").is_file()
    assert _check(hook_copy) == []
    (hooks / "b.py").unlink()
    assert "hooks/lib/a.py:2: missing hooks/lib/b.py" in _check(hook_copy)
    (hooks / "a.py").chmod(0o755)
    assert "executable bit differs from the library commit: hooks/lib/a.py" in _check(hook_copy)


def test_check_finds_helper_regardless_of_path_spelling(hook_copy):  # noqa: F811
    (hook_copy["library"] / "skills/alpha/install.py").write_text(
        'import sys\nfrom pathlib import Path\n'
        'sys.path.insert(0, str((Path(__file__).parents[3] / "hooks" / "lib").resolve()))\n'
        'import external_package, hook_entry as entry\n'
        'sys.path.append("../hooks/lib")\nimport another_external_package\n')
    _resync(hook_copy)
    root = hook_copy["dest"].parent
    assert _check(hook_copy) == []
    (root / "hooks/lib/hook_entry.py").unlink()
    assert "alpha/install.py:4: missing hooks/lib/hook_entry.py" in _check(hook_copy)


@pytest.mark.parametrize("case", ["invalid JSON", "list", "sha", "files", "executable", "hook_helpers_available"])
def test_check_reports_one_line_for_malformed_manifest(hook_copy, case):  # noqa: F811
    path = hook_copy["dest"].parent / "MANIFEST.json"
    manifest = json.loads(path.read_text())
    if case == "invalid JSON":
        path.write_text('{\n"sha":')
    elif case == "list":
        path.write_text("[]")
    else:
        manifest.pop(case, None)
        path.write_text(json.dumps(manifest))
    problems = _check(hook_copy)
    assert len(problems) == 1 and "invalid MANIFEST.json" in problems[0] and "\n" not in problems[0]


def test_check_only_ignores_regular_bytecode_inside_pycache(hook_copy):  # noqa: F811
    dest = hook_copy["dest"]
    cache = dest / "__pycache__"
    cache.mkdir()
    (cache / "good.pyc").write_bytes(b"\0")
    assert _check(hook_copy) == []
    (cache / "x.pyc").symlink_to(cache / "good.pyc")
    (cache / "notes.txt").write_text("stray")
    (dest / "alpha/elsewhere.pyc").write_bytes(b"\0")
    problems = _check(hook_copy)
    assert "symlink in the copy: __pycache__/x.pyc" in problems
    assert "not in MANIFEST.json: __pycache__/notes.txt" in problems
    assert "not in MANIFEST.json: alpha/elsewhere.pyc" in problems
    assert not any("good.pyc" in problem for problem in problems)
