"""Check the skills and shared Python helpers against a single copy manifest."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path


def copy_files(dest: Path, skip) -> tuple[dict[str, Path], list[str]]:
    """Keep existing skill keys and give the sibling helper tree its own hooks/lib/ prefix.

    `skip(rel)` is the sync's own skip rule (caches); a path it skips is neither listed nor flagged."""
    root, hooks = dest.parent, dest.parent / "hooks"
    strays = [p.name for p in root.iterdir() if p.name not in (dest.name, "MANIFEST.json", "hooks")]
    if hooks.is_dir():
        strays += [f"hooks/{p.name}" for p in hooks.iterdir() if p.name != "lib" or not p.is_dir()]
    elif hooks.exists():
        strays.append("hooks")
    problems = [f"not part of the copy (left by an interrupted sync?): {name}" for name in sorted(strays)]
    files = {}
    for folder, base in ((dest, dest), (hooks / "lib", root)):
        for path in folder.rglob("*"):
            rel = path.relative_to(base).as_posix()
            if path.is_symlink():
                problems.append(f"symlink in the copy: {rel}")
            elif path.is_file():
                if skip(rel):
                    continue
                if folder == dest and rel.startswith("hooks/lib/"):
                    problems.append(f"ambiguous manifest path: skills/{rel}")
                elif folder != dest and not rel.endswith(".py"):
                    problems.append(f"not a Python helper: {rel}")
                files[rel] = path
            elif not path.is_dir():
                problems.append(f"not a regular file in the copy: {rel}")
    return files, problems


def _manifest(path: Path) -> dict:
    """Validate the fields before comparing paths or building sets from them."""
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    if not isinstance(data.get("sha"), str):
        raise ValueError("expected a sha string")
    if not isinstance(data.get("files"), dict) or not all(isinstance(v, str) for v in data["files"].values()):
        raise ValueError("expected a files object with string hashes")
    for key in ("executable", "hook_helpers_available"):
        if not isinstance(data.get(key), list) or not all(isinstance(name, str) for name in data[key]):
            raise ValueError(f"expected a list of names in {key}")
    return data


def copy_problems(files: dict[str, Path], manifest_path: Path, lock: Path, sha: re.Pattern) -> list[str]:
    """The copy against its manifest and the lock: bytes, file set, commit."""
    if not manifest_path.is_file():
        return ["skills-library/MANIFEST.json is missing"]
    try:
        manifest = _manifest(manifest_path)
    except (ValueError, RecursionError) as exc:
        return [f"invalid MANIFEST.json: {exc}"]
    pinned = lock.read_text("utf-8").strip() if lock.is_file() else ""
    problems = [] if sha.match(pinned) else [f"skills-library.lock is not a 40-char SHA: {pinned!r}"]
    if manifest["sha"] != pinned:
        problems.append(f"MANIFEST.json was synced at {manifest['sha']!r}, the lock says {pinned!r}")
    on_disk = set(files)
    expected = manifest["files"]
    problems += [f"not in MANIFEST.json: {rel}" for rel in sorted(on_disk - set(expected))]
    problems += [f"missing from the copy: {rel}" for rel in sorted(set(expected) - on_disk)]
    problems += [f"changed since sync: {rel}" for rel in sorted(on_disk & set(expected))
                 if hashlib.sha256(files[rel].read_bytes()).hexdigest() != expected[rel]]
    executable = set(manifest["executable"])
    problems += [f"executable bit differs from the library commit: {rel}" for rel in sorted(on_disk & set(expected))
                 if bool(files[rel].stat().st_mode & 0o111) != (rel in executable)]
    return problems + hook_problems(files, set(manifest["hook_helpers_available"]))


def secret_problems(files: dict[str, Path], rules, waived: frozenset) -> list[str]:
    """The scanner's own rules over every copied file, Markdown included: the scanner skips .md
    for convenience, and skills are mostly Markdown (review round 3). Only a waived triple is
    skipped: no placeholder word, on the line (round 7) or in the value (round 8), waives anything."""
    problems = []
    for rel, path in sorted(files.items()):
        text = path.read_text("utf-8", errors="replace")
        for pattern, title, _ in rules._COMPILED:
            for match in pattern.finditer(text):
                number = text.count("\n", 0, match.start()) + 1
                if ((title.startswith("JWT (") and rules._is_public_anon_jwt(match.group(0)))
                        or (rel, number, match.group(0)) in waived):
                    continue
                problems.append(f"secret-shaped value in the copy: {rel}:{number} ({title})")
    return problems


def helper_imports(source: bytes, available: set[str]) -> list[tuple[int, str]]:
    """Absolute imports of pinned helper names, independent of sys.path or execution order."""
    imports = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names = [node.module]
        else:
            continue
        for module in names:
            name = module.partition(".")[0]
            if name in available:
                imports.append((node.lineno, name))
    return sorted(imports)


def hook_problems(files: dict[str, Path], available: set[str]) -> list[str]:
    problems = []
    for rel, path in sorted(files.items()):
        if not rel.endswith(".py"):
            continue
        try:
            imports = helper_imports(path.read_bytes(), available)
        except SyntaxError as exc:
            problems.append(f"{rel}:{exc.lineno}: cannot check hook imports: {exc.msg}")
            continue
        for line, name in imports:
            helper = f"hooks/lib/{name}.py"
            if helper not in files:
                problems.append(f"{rel}:{line}: missing {helper}")
    return problems
