"""Copy the skills library's own skills into skills-library/, and check the copy.

usage:
  python scripts/sync_skills_library.py sync <skills-library checkout> <sha>
  python scripts/sync_skills_library.py check

Edit home=library skills only in CleanExpo/skills-library. From the pinned commit's objects,
sync replaces skills-library/skills/ with whole skill folders (including tests and references)
and _EXTRAS, less caches. It rejects links, submodules, invalid names and bad SKILL.md files.

The available helpers are top-level hooks/lib/*.py modules except test_*.py. Starting with
every copied skill Python file, sync follows absolute imports of these names until no more
helpers are needed. Only this import closure goes into skills-library/hooks/lib/. MANIFEST.json
records all available names, the commit, file hashes and executable bits.

Run sync and check by hand before the normal release gate. Sync stages the copy and runs all
library_scan tests (scripts/library_scan_suite.py). Failures restore skills-library.lock and
exit non-zero. The image links ~/.claude/skills to the copy (Dockerfile).

CI runs check offline (tests/test_skills_library_sync.py). It checks that:
- files and modes match MANIFEST.json and the commit matches skills-library.lock;
- each absolute import in any copied Python file whose top-level name is in the recorded
  inventory has a matching hooks/lib/<name>.py, regardless of sys.path edits;
- the copy has _EXTRAS and all home=library skills except HELD_BACK, with matching names.
  HELD_BACK lists only library skills pending fixes to secret examples or dependencies;
- every file, including Markdown, passes the repo's secrets patterns and placeholder rule;
- OVERLAP_BASELINE lists exactly the library or machine-local skills still in PDO's skills/.
  That list only shrinks. The PDO copy takes precedence in Mission Control (src/tao/skills.py).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "skills-library" / "skills"
LOCK = ROOT / "skills-library.lock"
OVERLAP_BASELINE = ROOT / ".github" / "skills-library-overlap.baseline.txt"
HELD_BACK = ROOT / ".github" / "skills-library-held-back.txt"
_SHA = re.compile(r"^[0-9a-f]{40}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
# Shared files beside the skills that skill bodies name: router phrases, homes, the catalogue and
# rules, and library/ (web-tool-tiers.md, connections.md: where credentials live, never values).
_EXTRAS = ("index.md", "HOMES.json", "README.md", "CLAUDE.md", "library")
_SKIP_DIRS = {"node_modules", ".pytest_cache"}
_Entry = tuple[str, str, str]  # path, object id, mode
# The secrets check waives only these reviewed (file in the copy, line, whole matched text)
# triples. Waivers by pattern (review rounds 7-10) and by text alone (round 12) were each
# bypassed; a re-sync that moves or changes a waived line fails check until it is re-reviewed.
_WAIVED = frozenset({("use-railway/scripts/analyze-mysql.py", 102, 'PWD="$' + 'MYSQLPASSWORD"')})


def _homes(skills_dir: Path) -> dict[str, str]:
    return json.loads((skills_dir / "HOMES.json").read_text("utf-8"))["homes"]


def _frontmatter_name(text: str, default: str) -> str:
    from src.tao.skills import _parse_frontmatter  # the loader's own reading of a name

    meta, _ = _parse_frontmatter(text)
    return str(meta.get("name", default))


def _git(library: Path, *args: str) -> bytes:
    try:
        return subprocess.run(["git", "-C", str(library), *args], capture_output=True, check=True).stdout
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"git {args[0]} failed in {library}: {exc.stderr.decode(errors='replace').strip()}")


def _tree(library: Path, sha: str) -> dict[str, tuple[str, str]]:
    """Entries under skills/ and hooks/lib/ in the pinned commit: path -> (mode, object id).
    Read from git's objects, never the working tree, so an edited, untracked or ignored file in
    the checkout cannot reach the copy (review round 3)."""
    _git(library, "cat-file", "-e", f"{sha}^{{commit}}")
    entries = {}
    records = _git(library, "ls-tree", "-r", "-z", "--full-tree", sha, "--", "skills/", "hooks/lib")
    for record in records.split(b"\0"):
        if record:
            meta, path = record.split(b"\t", 1)
            mode, _, oid = meta.decode().split()
            entries[path.decode()] = (mode, oid)
    return entries


def _entries(tree: dict[str, tuple[str, str]], top: str) -> list[_Entry]:
    """(path, object id, mode) of each file of one skill or shared entry; a symlink or submodule stops it."""
    found = [(path, mo) for path, mo in tree.items() if path == top or path.startswith(top + "/")]
    if not found:
        raise ValueError(f"the commit has no {top}")
    for path, (mode, _) in found:
        if mode not in ("100644", "100755"):
            raise ValueError(f"refusing {path}: a symlink or submodule (mode {mode})")
    return [(p, oid, mode) for p, (mode, oid) in found if not _skipped(p)]


def _skipped(rel: str, *, directory: bool = False) -> bool:
    """Filter regular files or skill folder names. Always inspect cache contents for links and strays."""
    if directory:
        return rel in _SKIP_DIRS or rel == "__pycache__"
    parents = set(rel.split("/")[:-1])
    return bool(_SKIP_DIRS & parents) or ("__pycache__" in parents and rel.endswith(".pyc"))


def _plan(library: Path, sha: str) -> tuple[list[_Entry], dict[str, _Entry]]:
    """Skill roots and available helpers as (path, object id, mode) from the same commit."""
    tree = _tree(library, sha)

    def blob(path: str) -> str:
        return _git(library, "cat-file", "blob", tree[f"skills/{path}"][1]).decode("utf-8")

    if "skills/HOMES.json" not in tree:
        raise ValueError("the commit has no skills/HOMES.json")
    held = _baseline(HELD_BACK) or set()
    names = sorted(n for n, home in json.loads(blob("HOMES.json"))["homes"].items()
                   if home == "library" and n not in held)
    if not names:
        raise ValueError("HOMES.json names no library skills; refusing to sync an empty copy")
    plan = []
    for name in names:
        if not _NAME.match(name):
            raise ValueError(f"refusing skill name {name!r}: not a plain folder name")
        plan += _entries(tree, f"skills/{name}")
        if f"skills/{name}/SKILL.md" not in tree or _frontmatter_name(blob(f"{name}/SKILL.md"), name) != name:
            raise ValueError(f"refusing {name}: no SKILL.md, or its SKILL.md names a different skill")
    for extra in _EXTRAS:
        if extra not in names:  # library/ can itself be a skill
            plan += _entries(tree, f"skills/{extra}")
    if any(path.startswith("skills/hooks/lib/") for path, _, _ in plan):
        raise ValueError("skills/hooks/lib/ would conflict with helper paths in MANIFEST.json")
    helpers = {}
    if any(path.startswith("hooks/") for path in tree):
        for entry in _entries(tree, "hooks/lib"):
            if match := re.fullmatch(r"hooks/lib/(?!test_)([^/]+)\.py", entry[0]):
                helpers[match[1]] = entry
    return plan, helpers


def _stage(library: Path, sha: str, staged: Path, plan: list[_Entry], helpers: dict[str, _Entry]) -> dict:
    """Stage each reachable file once. Remove helpers when queued so cycles terminate."""
    from scripts.skills_library_checks import helper_imports

    available = set(helpers)
    pending = list(plan)
    files, executable = {}, set()
    while pending:
        rel, oid, mode = pending.pop()
        data = _git(library, "cat-file", "blob", oid)
        if rel.endswith(".py"):
            for _, name in helper_imports(data, available):
                if name in helpers:
                    pending.append(helpers.pop(name))
        path = staged / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755 if mode == "100755" else 0o644)
        key = rel.removeprefix("skills/")
        files[key] = hashlib.sha256(data).hexdigest()
        if mode == "100755":
            executable.add(key)
    return {"sha": sha, "files": dict(sorted(files.items())), "executable": sorted(executable),
            "hook_helpers_available": sorted(available)}


def _linked(dest: Path, lock: Path) -> list[Path]:
    root = dest.parent
    return [p for p in (root, dest, root / "hooks", root / "hooks/lib", root / "MANIFEST.json", lock)
            if p.is_symlink()]


def sync(library: Path, sha: str, dest: Path = DEST, lock: Path = LOCK, verify=None) -> int:
    """Replace dest with the library's home=library skills at commit sha; pin sha. Returns the skill count.
    verify() lists failures of the new copy; any failure restores the old lock and raises, so check fails."""
    if not _SHA.match(sha):
        raise ValueError(f"sha must be 40 lower-case hex characters, got {sha!r}")
    plan, helpers = _plan(library, sha)
    linked = _linked(dest, lock)
    if linked:
        raise ValueError(f"refusing to write through a symlink: {linked[0]}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # A fresh private directory, never a fixed name a stale symlink could already occupy (round 4).
    staged = Path(tempfile.mkdtemp(prefix=".skills-sync-", dir=dest.parent))
    try:
        manifest = _stage(library, sha, staged, plan, helpers)
        for rel, target in (("hooks/lib", dest.parent / "hooks/lib"), ("skills", dest)):
            if target.exists():
                shutil.rmtree(target)
            if (staged / rel).exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                (staged / rel).rename(target)
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    (dest.parent / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n", "utf-8")
    old_lock = lock.read_text("utf-8") if lock.is_file() else ""
    lock.write_text(sha + "\n", "utf-8")
    failures = verify() if verify else []
    if failures:
        lock.write_text(old_lock, "utf-8")
        raise ValueError("the new copy fails the library_scan suite:\n" + "\n".join(failures))
    return len({rel.split("/")[1] for rel, _, _ in plan if rel.startswith("skills/")}) - len(_EXTRAS)


def _baseline(path: Path) -> set[str] | None:
    if not path.is_file():
        return None
    lines = (line.split("#", 1)[0].strip() for line in path.read_text("utf-8").splitlines())
    return {line for line in lines if line}


def _home_problems(dest: Path, pdo_skills: Path, baseline: Path) -> list[str]:
    """What was copied against HOMES.json, and this repo's skills/ against the overlap list."""
    missing = [f"the copy has no {extra}" for extra in _EXTRAS if not (dest / extra).exists()]
    if missing:
        return missing
    homes = _homes(dest)
    held = _baseline(HELD_BACK) or set()
    wanted = {n for n, home in homes.items() if home == "library" and n not in held}
    # A shared folder can also be a library skill (`library` is both since library bb57abf2).
    copied = {p.name for p in dest.iterdir() if p.is_dir() and not _skipped(p.name, directory=True)
              and (p.name not in _EXTRAS or p.name in wanted)}
    problems = [] if wanted else ["HOMES.json names no library skills"]
    problems += [f"{n}: listed in {HELD_BACK.name} but its home is not library; remove the line"
                 for n in sorted(held) if homes.get(n) != "library"]
    problems += [f"copied but home is not library: {n}" for n in sorted(copied - wanted)]
    problems += [f"home=library but not copied: {n}" for n in sorted(wanted - copied)]
    for n in sorted(copied & wanted):
        skill_md = dest / n / "SKILL.md"
        if not skill_md.is_file():
            problems.append(f"copied folder without SKILL.md: {n}")
        elif _frontmatter_name(skill_md.read_text("utf-8"), n) != n:
            problems.append(f"{n}: its SKILL.md names a different skill")
    listed = _baseline(baseline)
    if listed is None:
        return problems + [f"{baseline.name} is missing"]
    local = {p.parent.name for p in pdo_skills.glob("*/SKILL.md")}
    overlap = {n for n in local if homes.get(n) in ("library", "machine-local")}
    problems += [f"{n}: its home is {homes[n]}, so edit it there, not in skills/ (or merge "
                 "and delete this copy)" for n in sorted(overlap - listed)]
    problems += [f"{n}: listed in {baseline.name} but no longer overlaps; remove the line"
                 for n in sorted(listed - overlap)]
    return problems


def _scanner_rules():
    """This repo's secrets scanner (handoff-loop audit-secrets), loaded for its patterns and its
    public-JWT rule. It parses argv at import, so it is given its own dry-run arguments."""
    spec = importlib.util.spec_from_file_location("_secrets_rules", ROOT / "scripts" / "secrets_check.py")
    rules = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, ["secrets_check", "--repo-root", str(ROOT), "--dry-run"]
    try:
        spec.loader.exec_module(rules)
    finally:
        sys.argv = argv
    return rules


def check(dest: Path = DEST, pdo_skills: Path = ROOT / "skills", baseline: Path = OVERLAP_BASELINE,
          lock: Path = LOCK) -> list[str]:
    """Every problem with the copy, as one line each. Empty means clean."""
    from scripts.skills_library_checks import copy_files, copy_problems, secret_problems

    linked = _linked(dest, lock)
    if linked:
        return [f"symlink where the copy should be: {p}" for p in linked]
    if not dest.is_dir():
        return [f"{dest} does not exist"]
    files, problems = copy_files(dest, skip=_skipped)
    return (problems + copy_problems(files, dest.parent / "MANIFEST.json", lock, _SHA)
            + _home_problems(dest, pdo_skills, baseline) + secret_problems(files, _scanner_rules(), _WAIVED))


def main(argv: list[str]) -> int:
    if argv[:1] == ["sync"] and len(argv) == 3:
        from scripts.library_scan_suite import run  # every test that reads the copy (UNI-3842)
        print(f"copied {sync(Path(argv[1]), argv[2], verify=lambda: run(ROOT))} library skills at {argv[2]}")
        return 0
    if argv == ["check"]:
        problems = check()
        for line in problems:
            print("FAIL", line)
        print("skills-library copy: clean" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    print(__doc__.split("\n\n", 1)[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(main(sys.argv[1:]))
