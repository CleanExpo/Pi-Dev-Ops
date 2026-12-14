"""Check the skills and shared Python helpers against a single copy manifest."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path


def copy_files(dest: Path, skip=lambda rel: False) -> tuple[dict[str, Path], list[str]]:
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
            if skip(rel):
                continue
            if path.is_symlink():
                problems.append(f"symlink in the copy: {rel}")
            elif path.is_file():
                if folder == dest and rel.startswith("hooks/lib/"):
                    problems.append(f"ambiguous manifest path: skills/{rel}")
                elif folder != dest and not rel.endswith(".py"):
                    problems.append(f"not a Python helper: {rel}")
                files[rel] = path
    return files, problems


def copy_problems(files: dict[str, Path], manifest_path: Path, lock: Path, sha: re.Pattern) -> list[str]:
    """The copy against its manifest and the lock: bytes, file set, commit."""
    if not manifest_path.is_file():
        return ["skills-library/MANIFEST.json is missing"]
    manifest = json.loads(manifest_path.read_text("utf-8"))
    pinned = lock.read_text("utf-8").strip() if lock.is_file() else ""
    problems = [] if sha.match(pinned) else [f"skills-library.lock is not a 40-char SHA: {pinned!r}"]
    if manifest.get("sha") != pinned:
        problems.append(f"MANIFEST.json was synced at {manifest.get('sha')!r}, the lock says {pinned!r}")
    on_disk = set(files)
    expected = manifest.get("files", {})
    problems += [f"not in MANIFEST.json: {rel}" for rel in sorted(on_disk - set(expected))]
    problems += [f"missing from the copy: {rel}" for rel in sorted(set(expected) - on_disk)]
    problems += [f"changed since sync: {rel}" for rel in sorted(on_disk & set(expected))
                 if hashlib.sha256(files[rel].read_bytes()).hexdigest() != expected[rel]]
    executable = set(manifest.get("executable", []))
    problems += [f"executable bit differs from the library commit: {rel}" for rel in sorted(on_disk & set(expected))
                 if bool(files[rel].stat().st_mode & 0o111) != (rel in executable)]
    return problems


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


def _hook_path(expr: ast.expr, names: set[str]) -> bool:
    """Recognise a literal path, os.path.join or Path division, including a named path."""
    match expr:
        case ast.Name(id=name):
            return name in names
        case ast.Constant(value=str(value)):
            return value.replace("\\", "/").rstrip("/").split("/")[-2:] == ["hooks", "lib"]
        case ast.JoinedStr(values=[*_, last]):
            return _hook_path(last, names)
        case ast.BinOp(left=ast.BinOp(op=ast.Div(), right=ast.Constant(value="hooks")),
                       op=ast.Div(), right=ast.Constant(value="lib")):
            return True
        case ast.Call(args=[*_, ast.Constant(value="hooks"), ast.Constant(value="lib")]):
            return True
        case ast.BinOp(op=ast.Div(), right=last) | ast.Call(args=[*_, last]):
            return _hook_path(last, names)
        case _:
            return False


def _hook_imports(tree: ast.Module) -> list[tuple[int, str]]:
    """Read imports in source order without importing or executing the copied code."""
    names: set[str] = set()
    imports = []
    added = False
    nodes = (n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.Call, ast.Import, ast.ImportFrom)))
    for node in sorted(nodes, key=lambda n: (n.lineno, n.col_offset)):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if _hook_path(node.value, names):
                        names.add(target.id)
                    else:
                        names.discard(target.id)
        elif isinstance(node, ast.Call) and node.args:
            method = ast.unparse(node.func)
            path = node.args[-1]
            if method in ("sys.path.insert", "sys.path.append") and _hook_path(path, names):
                added = True
            elif (method == "sys.path.extend" and isinstance(path, (ast.List, ast.Tuple))
                  and any(_hook_path(item, names) for item in path.elts)):
                added = True
        elif added and isinstance(node, ast.ImportFrom) and not node.level and node.module:
            imports.append((node.lineno, node.module))
        elif added and isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
    return imports


def hook_problems(files: dict[str, Path]) -> list[str]:
    problems = []
    for rel, path in sorted(files.items()):
        if not rel.endswith(".py"):
            continue
        source = path.read_bytes()
        if b"hooks" not in source or b"lib" not in source:
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            problems.append(f"{rel}:{exc.lineno}: cannot check hook imports: {exc.msg}")
            continue
        for line, module in _hook_imports(tree):
            name = module.split(".", 1)[0]
            helper = f"hooks/lib/{name}.py"
            if name not in sys.stdlib_module_names and helper not in files:
                problems.append(f"{rel}:{line}: missing {helper}")
    return problems
