"""RA-8289: the Linear evidence audit never touches CCW CRM, from the default list or a flag."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "linear_evidence_audit.py"
CCW_CRM = "40c7dc3d-35ff-4e2c-ac1e-f903c1f5c856"


def load():
    spec = importlib.util.spec_from_file_location("linear_evidence_audit_ra8289", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ccw_crm_is_not_in_the_default_project_list():
    assert CCW_CRM not in load().DEFAULT_PROJECT_IDS


def test_ccw_crm_is_dropped_even_when_passed_on_the_command_line():
    audit = load()
    assert audit.audited_projects(f"aaa, {CCW_CRM},bbb,") == ["aaa", "bbb"]


def test_main_never_queries_ccw_crm(monkeypatch):
    audit = load()
    seen: list[list[str]] = []
    monkeypatch.setenv("LINEAR_API_KEY", "test-not-a-key")
    monkeypatch.setattr(audit, "recently_completed", lambda _k, ids, _s: seen.append(list(ids)) or [])
    monkeypatch.setattr(audit, "stale_active", lambda _k, ids, _d: seen.append(list(ids)) or [])
    monkeypatch.setattr(sys, "argv", ["audit", "--dry-run", "--project-ids", f"keep,{CCW_CRM}"])
    assert audit.main() == 0
    assert seen == [["keep"], ["keep"]]
