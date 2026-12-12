"""tests/test_secret_bank_callers.py - UNI-2800 Slice 1: every caller takes its list from scripts/secret_bank.py.

Python 3.12 only (L5): these import app.server, which is 3.11+. S1-AC-1 identity and source scans, S1-AC-5
detection unchanged, S1-AC-6 launch paths, S1-AC-9 server guard, S1-AC-10 source readers, L4 exit codes.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import account_map_secrets as secrets  # noqa: E402
import scripts.secret_bank as bank  # noqa: E402
import secret_bank_callers_helpers as h  # noqa: E402
from scripts import sync_claude_sessions as sync  # noqa: E402

ACTIVE = tuple(sys.version_info[:2]) >= (3, 11)
pytestmark = pytest.mark.skipif(not ACTIVE, reason="app.server needs Python 3.11 or newer (L5)")
SCRIPTS = ("sync_claude_sessions", "secrets_check")


def _probe(monkeypatch, path, argv=None):
    """Exec `path` as a non-main module with the bank unimportable; the exception class that escaped, or None."""
    monkeypatch.setitem(sys.modules, "scripts.secret_bank", None)
    monkeypatch.setattr(sys, "argv", argv or ["probe"])
    spec = importlib.util.spec_from_file_location("probe_" + Path(path).stem, str(path))
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except BaseException as exc:  # noqa: BLE001 - the test wants whatever escapes, SystemExit included
        return type(exc)
    return None


def _args(name, tmp_path):
    return ["probe", "--repo-root", str(tmp_path), "--dry-run"] if name == "secrets_check" else None


def _lonely_copy(tmp_path, name):
    """scripts/<name>.py alone in a tree: no secret_bank beside it."""
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / (name + ".py"), tmp_path / "scripts" / (name + ".py"))
    return tmp_path / "scripts" / (name + ".py")


# --- S1-AC-1: one owner, by identity and by source scan ----------------------------------------------


def test_scanner_and_sync_hold_the_banks_own_objects():
    from app.server import scanner
    assert scanner._SECRET_PATTERNS is bank.SCANNER_PATTERNS
    assert sync._SECRET_PATTERNS is bank.TRANSCRIPT_PATTERNS


def test_secrets_check_holds_the_banks_own_object_in_a_subprocess(tmp_path):
    code = ("import importlib.util, sys; sys.argv = ['secrets_check', '--dry-run', '--repo-root', %r]; "
            "import scripts.secret_bank as b; s = importlib.util.spec_from_file_location('sc', %r); m = importlib.util.module_from_spec(s); "
            "s.loader.exec_module(m); assert m._SECRET_PATTERNS is b.SECRETS_CHECK_PATTERNS; print('IDENTITY-OK')")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run([sys.executable, "-c", code % (str(tmp_path), str(ROOT / "scripts" / "secrets_check.py"))],
                          cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
    assert "IDENTITY-OK" in proc.stdout, proc.stderr[-800:]


def test_no_second_owner_no_bare_import_and_no_stray_except_anywhere_in_the_repo():
    files = h.repo_python_files(ROOT)
    assert len(files) > 500
    assert h.local_copies(files) == []
    assert h.bare_imports(files) == []
    assert h.bad_guards(ROOT, files) == []


def test_the_scans_go_red_on_planted_violations(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("_SECRET_PATTERNS = [('a', 'b', 'c')]\nimport secret_bank\n"
                   "try:\n    from scripts.secret_bank import X\nexcept ImportError:\n    X = []\n", encoding="utf-8")
    assert h.local_copies([bad]) and h.bare_imports([bad]) and h.bad_guards(tmp_path, [bad])
    copy = tmp_path / "scripts"
    copy.mkdir()
    swallowed = copy / "secrets_check.py"
    swallowed.write_text("try:\n    from scripts.secret_bank import X\nexcept ImportError:\n    X = []\n", encoding="utf-8")
    assert h.bad_guards(tmp_path, [swallowed]), "an except that does not end in a bare raise must fail even in an allowed file"


# --- L4 and S1-AC-6: failing loud, launching from anywhere -----------------------------------------------


@pytest.mark.parametrize("name", SCRIPTS)
def test_importing_a_script_without_the_bank_raises_importerror_not_systemexit(monkeypatch, tmp_path, name):
    escaped = _probe(monkeypatch, ROOT / "scripts" / (name + ".py"), _args(name, tmp_path))
    assert escaped is not None and issubclass(escaped, ImportError) and not issubclass(escaped, SystemExit)


@pytest.mark.parametrize("name", SCRIPTS)
def test_running_a_script_without_the_bank_exits_2_and_says_why(tmp_path, name):
    script = _lonely_copy(tmp_path, name)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run([sys.executable, str(script), "--help"], cwd=str(tmp_path.parent), env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2 and "cannot load scripts.secret_bank" in proc.stderr


def test_mutant_a_handler_without_raise_is_caught_by_the_import_probe(monkeypatch, tmp_path):
    mutant = _lonely_copy(tmp_path, "sync_claude_sessions")
    source = mutant.read_text(encoding="utf-8")
    assert "        sys.exit(2)\n    raise\n" in source
    mutant.write_text(source.replace("        sys.exit(2)\n    raise\n", "        sys.exit(2)\n", 1), encoding="utf-8")
    escaped = _probe(monkeypatch, mutant)
    assert escaped is None or not issubclass(escaped, ImportError)


@pytest.mark.parametrize("py", [sys.executable, "/usr/bin/python3"])
def test_launching_every_script_from_another_directory_imports_the_bank(tmp_path, py):
    if py != sys.executable and not Path(py).exists():
        pytest.skip("no /usr/bin/python3")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    for name in SCRIPTS:
        proc = subprocess.run([py, str(ROOT / "scripts" / (name + ".py")), "--help"], cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, (py, name, proc.stderr[-400:])


def test_the_dockerfile_copies_the_folder_that_holds_the_bank():
    copied = h.dockerfile_copies((ROOT / "Dockerfile").read_text(encoding="utf-8"))
    assert "scripts" in copied and "app/server" in copied
    assert "scripts" not in h.dockerfile_copies("COPY app/server/ ./app/server/\nCOPY src/ ./src/\n")


def test_the_server_imports_with_only_the_dockerfiles_folders_on_the_path(tmp_path):
    tree = tmp_path / "pi-ceo"
    for folder in ("app/server", "scripts"):  # real copies: a symlink would resolve back to this checkout
        shutil.copytree(ROOT / folder, tree / folder, ignore=shutil.ignore_patterns("__pycache__", "data", "logs"))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(tree)
    code = "import app.server.scanner, app.server.conversation_redaction as c; assert c._REDACTION_BANK_COMPLETE; print('SERVER-OK')"
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=300)
    assert "SERVER-OK" in proc.stdout, proc.stderr[-800:]


# --- S1-AC-9: the server guard still sees the failure ------------------------------------------------------


def test_the_server_guard_still_reports_incomplete_when_the_bank_cannot_load(monkeypatch):
    from app.server import conversation_redaction as guard
    assert guard._REDACTION_BANK_COMPLETE is True and len(guard._REDACTION_BANK) == 26
    monkeypatch.delitem(sys.modules, "scripts.sync_claude_sessions", raising=False)
    monkeypatch.setitem(sys.modules, "scripts.secret_bank", None)
    broken, complete = guard._build_redaction_bank()
    assert complete is False and broken
    monkeypatch.delitem(sys.modules, "scripts.secret_bank")
    monkeypatch.delitem(sys.modules, "scripts.sync_claude_sessions", raising=False)
    healthy, complete = guard._build_redaction_bank()
    assert complete is True and len(healthy) == 26


# --- S1-AC-10: the source readers -------------------------------------------------------------------------


def _history_module():
    spec = importlib.util.spec_from_file_location("secrets_history_probe", str(ROOT / "scripts" / "secrets_history_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_history_check_reads_all_14_patterns_from_the_bank_and_fails_closed(monkeypatch, tmp_path):
    module = _history_module()
    assert Path(module.REPO).resolve() == ROOT, "REPO must derive from __file__, not a hardcoded D: path"
    assert [tuple(row) for row in module.load_patterns()] == [tuple(row) for row in bank.SECRETS_CHECK_PATTERNS]
    assert len(module.load_patterns()) == 14
    (tmp_path / "scripts").mkdir()
    source = (ROOT / "scripts" / "secret_bank.py").read_text(encoding="utf-8")
    (tmp_path / "scripts" / "secret_bank.py").write_text(source.replace("SECRETS_CHECK_PATTERNS:", "RENAMED_PATTERNS:", 1), encoding="utf-8")
    monkeypatch.setattr(module, "REPO", str(tmp_path))
    with pytest.raises(SystemExit) as caught:
        module.load_patterns()
    assert "SECRETS_CHECK_PATTERNS" in str(caught.value)


def test_the_account_map_check_reads_the_scanner_patterns_from_the_bank_and_fails_closed(monkeypatch, tmp_path):
    secrets._scanner_cache.clear()
    assert [p.pattern for p in secrets.scanner_patterns()] == [row[0] for row in bank.SCANNER_PATTERNS]
    renamed = tmp_path / "secret_bank.py"
    renamed.write_text((ROOT / "scripts" / "secret_bank.py").read_text(encoding="utf-8").replace("SCANNER_PATTERNS:", "RENAMED_PATTERNS:", 1), encoding="utf-8")
    monkeypatch.setattr(secrets, "SCANNER_PATH", renamed)
    with pytest.raises(secrets.ScannerPatternsError) as caught:
        secrets.scanner_patterns()
    assert "SCANNER_PATTERNS" in str(caught.value)


# --- S1-AC-5: detection did not move ------------------------------------------------------------------------


def test_scanner_findings_are_the_same_as_at_a733d64f():
    from app.server import scanner
    probe = scanner.SecurityScanner()
    got = {name: [(f.title, f.severity, f.fingerprint, f.line_number) for f in probe._check_secrets(text, name)]
           for name, text in h.DETECT_FILES.items()}
    assert {n: v[0] for n, v in got.items() if v} == h.EXPECTED_SCANNER_FINDINGS
    assert all(len(v) <= 1 for v in got.values())


def test_secrets_check_findings_are_the_same_as_at_a733d64f(tmp_path):
    tree = tmp_path / "fixture"
    tree.mkdir()
    code, findings = h.secrets_check_findings(ROOT, tree)
    assert code == 1 and sorted(findings) == sorted(h.EXPECTED_SECRETS_CHECK_FINDINGS)
