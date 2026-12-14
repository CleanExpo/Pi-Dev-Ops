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
