"""Copy the skills library's own skills into skills-library/, and check the copy.

usage:
  python scripts/sync_skills_library.py sync <skills-library checkout> <sha>
  python scripts/sync_skills_library.py check

One home per skill (CleanExpo/skills-library skills/HOMES.json): a skill whose home is
"library" is edited only there. `sync` copies each such skill's whole folder (its SKILL.md
names sibling references, scripts and tests it needs), less caches, plus the library's
skills/index.md (router phrases), HOMES.json and the other _EXTRAS, into skills-library/skills/,
replacing what was there. It also copies only Python files from hooks/lib/ to skills-library/hooks/lib/
with the same exclusions. All files come from commit <sha>'s objects, never the working tree.
skills-library.lock pins that commit. MANIFEST.json records it and every file's sha256, keeping
skill paths relative to skills/ and helper paths under hooks/lib/. A symlink or submodule, a name
that is not a plain folder name, or a SKILL.md that is missing or whose frontmatter name differs
from its folder stops the sync before anything is replaced.

Run by hand, like any other change: sync, check, then the normal release gate (tests and an
independent review of the exact commit) before the branch is pushed. Nothing syncs on a timer.
`sync` stages the copy and runs every library_scan test (scripts/library_scan_suite.py) before it
keeps the new lock; on any failure it lists them all, restores the old lock and exits non-zero.
The image links ~/.claude/skills to the copy (Dockerfile), because library skills name their
own files by that path.

`check` needs no network, so CI runs it on every PR (tests/test_skills_library_sync.py):
- the files on disk are exactly MANIFEST.json's, byte for byte, and its commit is the lock's;
- after a copied Python file adds hooks/lib to sys.path, each non-standard module it imports
  must have a matching hooks/lib/<name>.py in the copy;
- the copy holds the shared files (_EXTRAS) and at least one skill, and every home=library skill
  not listed in HELD_BACK is there, named as its folder, with nothing else beside them;
- HELD_BACK names only home=library skills. A skill is held back while its files fail this
  repo's secrets gate (handoff-loop's audit-secrets) on example values, or run a held-back
  skill's files; it ships once the library rewrites them. Mission Control could not load it
  before this copy existed, so nothing regresses.
- every copied file, Markdown included, passes this repo's secrets scanner's patterns and
  placeholder rule (the scanner itself skips .md);
- a skill in this repo's skills/ whose home is the library or a single machine is listed in
  OVERLAP_BASELINE, which must exist and only shrinks: a listed skill with no PDO copy left
  fails too. While a name is listed, the skills/ copy is the one Mission Control loads
  (src/tao/skills.py), so today's behaviour does not change.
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
# Caches and installed packages; a skill's tests are copied, since its SKILL.md may tell the
# agent to run them (review round 2).
_SKIP_DIRS = {"__pycache__", "node_modules", ".pytest_cache"}
_SKIP_FILES = re.compile(r"^.*\.pyc$")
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


def _entries(tree: dict[str, tuple[str, str]], top: str) -> list[tuple[str, str, str]]:
    """(path, object id, mode) of each file of one skill or shared entry; a symlink or submodule stops it."""
    found = [(path, mo) for path, mo in tree.items() if path == top or path.startswith(top + "/")]
    if not found:
        raise ValueError(f"the commit has no {top}")
    for path, (mode, _) in found:
        if mode not in ("100644", "100755"):
            raise ValueError(f"refusing {path}: a symlink or submodule (mode {mode})")
    return [(p, oid, mode) for p, (mode, oid) in found if not _skipped(p)]


def _skipped(rel: str) -> bool:
    """The one skip rule: caches the copy never carries. `sync` drops them and `check` ignores them,
    so running a copied installer or test (which writes __pycache__) does not make the copy unclean."""
    return bool(_SKIP_DIRS & set(rel.split("/")[:-1]) or _SKIP_FILES.match(rel.rsplit("/", 1)[-1]))


def _plan(library: Path, sha: str) -> list[tuple[str, str, str]]:
    """(path relative to the copy, object id, mode) for everything sync will write."""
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
        plan += _entries(tree, f"skills/{extra}")
    if any(path.startswith("skills/hooks/lib/") for path, _, _ in plan):
        raise ValueError("skills/hooks/lib/ would conflict with helper paths in MANIFEST.json")
    if any(path.startswith("hooks/") for path in tree):
        plan += [entry for entry in _entries(tree, "hooks/lib") if entry[0].endswith(".py")]
    return plan


def _linked(dest: Path, lock: Path) -> list[Path]:
    root = dest.parent
    return [p for p in (root, dest, root / "hooks", root / "hooks/lib", root / "MANIFEST.json", lock)
            if p.is_symlink()]


def sync(library: Path, sha: str, dest: Path = DEST, lock: Path = LOCK, verify=None) -> int:
    """Replace dest with the library's home=library skills at commit sha; pin sha. Returns the skill count.
    verify() lists failures of the new copy; any failure restores the old lock and raises, so check fails."""
    if not _SHA.match(sha):
        raise ValueError(f"sha must be 40 lower-case hex characters, got {sha!r}")
    plan = _plan(library, sha)
    linked = _linked(dest, lock)
    if linked:
        raise ValueError(f"refusing to write through a symlink: {linked[0]}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # A fresh private directory, never a fixed name a stale symlink could already occupy (round 4).
    staged = Path(tempfile.mkdtemp(prefix=".skills-sync-", dir=dest.parent))
    try:
        for rel, oid, mode in plan:
            (staged / rel).parent.mkdir(parents=True, exist_ok=True)
            (staged / rel).write_bytes(_git(library, "cat-file", "blob", oid))
            # Keep the commit's executable bit: skills run their scripts directly (review round 11).
            (staged / rel).chmod(0o755 if mode == "100755" else 0o644)
        files = {rel.removeprefix("skills/"): hashlib.sha256((staged / rel).read_bytes()).hexdigest()
                 for rel, _, _ in sorted(plan)}
        manifest = {"sha": sha, "files": files,
                    "executable": sorted(rel.removeprefix("skills/") for rel, _, mode in plan if mode == "100755")}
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
    copied = {p.name for p in dest.iterdir() if p.is_dir() and (p.name not in _EXTRAS or p.name in wanted)}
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
    from scripts.skills_library_checks import copy_files, copy_problems, hook_problems, secret_problems

    linked = _linked(dest, lock)
    if linked:
        return [f"symlink where the copy should be: {p}" for p in linked]
    if not dest.is_dir():
        return [f"{dest} does not exist"]
    files, problems = copy_files(dest, skip=_skipped)
    return (problems + copy_problems(files, dest.parent / "MANIFEST.json", lock, _SHA)
            + _home_problems(dest, pdo_skills, baseline) + secret_problems(files, _scanner_rules(), _WAIVED)
            + hook_problems(files))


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
