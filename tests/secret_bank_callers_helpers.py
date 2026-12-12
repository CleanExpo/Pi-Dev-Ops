"""Helpers for tests/test_secret_bank_callers.py (UNI-2800 S1-AC-1, S1-AC-5, S1-AC-6). Python 3.12 only.

Source scans take explicit path lists so each scan can also be pointed at a planted bad file (seen red).
The detection fixture was captured at a733d64f (before any edit); its findings are committed below.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

ALLOWED_GUARDS = ("scripts/secrets_check.py", "scripts/sync_claude_sessions.py")

# --- detection fixture (S1-AC-5): text built from pieces; findings as captured at a733d64f ----------
_F = "FAKE"
DETECT_FILES = {
    "a1.py": 'k = "sk-ant-api' + _F + "x" * 40 + '"\n',
    "a2.py": 'g = "ghp_' + _F + "a" * 32 + '"\n',
    "a3.py": 'l = "lin_api_' + _F + "b" * 36 + '"\n',
    "a4.py": 'a = "AKIA' + _F + "C" * 12 + '"\n',
    "a5.py": 'o = "sk-' + _F + "d" * 44 + '"\n',
    "a6.py": 'password = "' + _F + 'hunter22xyz"\n',
    "a7.py": 'api_key = "' + _F + 'zzzzzzzz1234"\n',
    "a8.txt": "-----BEGIN " + "RSA PRIVATE KEY-----\nxx\n",
    "a9.py": 'h = "Bearer ' + _F + "q" * 30 + '"\n',
    "b1.py": 'db_url = "postgresql://u:' + _F + 'pw@h/db"\n',
    "b2.py": 'j = "eyJ' + _F + "a" * 12 + ".eyJ" + _F + "b" * 12 + "." + _F + "c" * 24 + '"\n',
    "b3.py": 's = "sk_' + "live_" + _F + "e" * 20 + '"\n',
    "b4.py": 's = "sk_' + "test_" + _F + "e" * 20 + '"\n',
    "b5.py": 't = "123456789:AA' + _F + "f" * 34 + '"\n',
    "b6.py": "clean = 1\n",
}
EXPECTED_SCANNER_FINDINGS = {
    "a1.py": ("Secret detected: Anthropic API key", "critical", "8b9324756a6aafd4", 1),
    "a2.py": ("Secret detected: GitHub personal access token", "critical", "3bc621184e63a33e", 1),
    "a3.py": ("Secret detected: Linear API key", "critical", "244bcb465d22c5c1", 1),
    "a4.py": ("Secret detected: AWS access key ID", "critical", "318c3ebd85c61405", 1),
    "a5.py": ("Secret detected: OpenAI API key", "critical", "7f556ba9943813bb", 1),
    "a6.py": ("Secret detected: Hardcoded password", "high", "adbd7a847b484a04", 1),
    "a7.py": ("Secret detected: Hardcoded secret", "high", "a5d59a5a9b8b82cb", 1),
    "a8.txt": ("Secret detected: Private key in source", "critical", "70b2ec64cd3d8ac4", 1),
    "a9.py": ("Secret detected: Bearer token in source", "high", "8c5611458a974c7d", 1),
    "b1.py": ("Secret detected: DB connection string", "high", "fadc84f821088b9b", 1),
}
EXPECTED_SECRETS_CHECK_FINDINGS = [
    ("CRITICAL", "a1.py", 1, "Anthropic API key"), ("CRITICAL", "a2.py", 1, "GitHub personal access token"),
    ("CRITICAL", "a3.py", 1, "Linear API key"), ("CRITICAL", "a4.py", 1, "AWS access key ID"),
    ("CRITICAL", "a5.py", 1, "OpenAI API key"), ("HIGH", "a6.py", 1, "Hardcoded password"),
    ("HIGH", "a7.py", 1, "Hardcoded secret"), ("CRITICAL", "a8.txt", 1, "Private key in source"),
    ("HIGH", "a9.py", 1, "Bearer token in source"), ("HIGH", "b1.py", 1, "DB connection string"),
    ("CRITICAL", "b2.py", 1, "JWT (Supabase service-role/anon key or similar)"),
    ("CRITICAL", "b3.py", 1, "Stripe LIVE secret key"), ("HIGH", "b4.py", 1, "Stripe test secret key"),
    ("CRITICAL", "b5.py", 1, "Telegram bot token"),
]
_FINDING = re.compile(r"^\s+\[(\w+)\]\s+(\S+):(\d+) — (.+)$")


def secrets_check_findings(root, tree):
    """Run scripts/secrets_check.py --dry-run over a git-tracked fixture tree; (returncode, findings)."""
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}
    for name, text in DETECT_FILES.items():
        (tree / name).write_text(text, encoding="utf-8")
    for step in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run(["git"] + step, cwd=str(tree), env=env, check=True, capture_output=True)
    proc = subprocess.run([sys.executable, str(root / "scripts" / "secrets_check.py"), "--repo-root", str(tree), "--dry-run"],
                          cwd=str(tree.parent), env=env, capture_output=True, text=True, timeout=300)
    rows = [m.groups() for m in map(_FINDING.match, proc.stdout.splitlines()) if m]
    return proc.returncode, [(s, f, int(n), t) for s, f, n, t in rows]


# --- source scans (S1-AC-1, R1a, L4) --------------------------------------------------------------------


def repo_python_files(root):
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py"],
                            cwd=str(root), capture_output=True, text=True, check=True).stdout.split("\n")
    return [root / p for p in listed if p and not p.startswith("skills-library/") and (root / p).is_file()]


def _tree(path):
    try:
        return ast.parse(Path(path).read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return None


def local_copies(paths):
    """Module-level `_SECRET_PATTERNS = [...]` literals: a second owner of the list."""
    found = []
    for path in paths:
        for node in (_tree(path) or ast.parse("")).body:
            targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and any(getattr(t, "id", "") == "_SECRET_PATTERNS" for t in targets) \
                    and isinstance(node.value, (ast.List, ast.Tuple)):
                found.append((str(path), node.lineno))
    return found


def bare_imports(paths):
    """`import secret_bank` / `from secret_bank import ...`: a second module object (R1a)."""
    found = []
    for path in paths:
        for node in ast.walk(_tree(path) or ast.parse("")):
            if isinstance(node, ast.ImportFrom) and node.module == "secret_bank" and node.level == 0:
                found.append((str(path), node.lineno))
            if isinstance(node, ast.Import) and any(a.name == "secret_bank" for a in node.names):
                found.append((str(path), node.lineno))
    return found


def _imports_bank(statement):
    if isinstance(statement, ast.ImportFrom):
        return "secret_bank" in (statement.module or "") or any(a.name == "secret_bank" for a in statement.names)
    return isinstance(statement, ast.Import) and any("secret_bank" in a.name for a in statement.names)


def _rel(root, path):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def bad_guards(root, paths):
    """An `except` around a secret_bank import is allowed only in the two scripts, ending in a bare `raise`."""
    found = []
    for path in paths:
        rel = _rel(root, path)
        for node in ast.walk(_tree(path) or ast.parse("")):
            if isinstance(node, ast.Try) and any(_imports_bank(s) for s in node.body):
                bare = all(h.body and isinstance(h.body[-1], ast.Raise) and h.body[-1].exc is None for h in node.handlers)
                if rel not in ALLOWED_GUARDS or not bare or not node.handlers:
                    found.append((rel, node.lineno))
    return found


def dockerfile_copies(text):
    """Directory sources of every `COPY src/ ./dest/` line."""
    rows = [line.split() for line in text.splitlines() if line.startswith("COPY ") and "--from" not in line]
    return [parts[1].rstrip("/") for parts in rows if len(parts) == 3 and parts[1].endswith("/")]
