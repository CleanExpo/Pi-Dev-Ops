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


def test_upper_case_ccw_crm_id_is_dropped_too():
    audit = load()
    assert audit.audited_projects(f"keep,{CCW_CRM.upper()}") == ["keep"]


def test_empty_or_all_hands_off_selection_queries_nothing(monkeypatch):
    audit = load()
    monkeypatch.setenv("LINEAR_API_KEY", "test-not-a-key")
    calls: list[str] = []
    monkeypatch.setattr(audit, "gql", lambda *a, **k: calls.append("gql") or {})
    for flag in ("", CCW_CRM, CCW_CRM.upper()):
        monkeypatch.setattr(sys, "argv", ["audit", "--dry-run", "--project-ids", flag])
        assert audit.main() == 1
    assert calls == []


def _write_run(audit, monkeypatch, project_of_issue):
    """Run main() for real with a fake Linear; return the mutation names that were sent."""
    sent: list[str] = []
    issue = {"id": "i1", "identifier": "X-1", "title": "t", "updatedAt": "2026-01-01",
             "team": {"id": "t1"}, "labels": {"nodes": []}, "attachments": {"nodes": []},
             "comments": {"nodes": []}}

    def fake_gql(_key, query, variables=None):
        if "issue(id:" in query:
            seen = project_of_issue.pop(0) if isinstance(project_of_issue, list) else project_of_issue
            if isinstance(seen, Exception):
                raise seen
            return {"issue": {"project": seen}}
        if "mutation" in query:
            sent.append(query.split("{")[1].split("(")[0].strip() if "{" in query else query)
        return {"team": {"labels": {"nodes": [{"id": "l", "name": audit.SUSPECT_LABEL}]}}}

    monkeypatch.setenv("LINEAR_API_KEY", "test-not-a-key")
    monkeypatch.setattr(audit, "gql", fake_gql)
    monkeypatch.setattr(audit, "recently_completed", lambda *_a: [issue])
    monkeypatch.setattr(audit, "stale_active", lambda *_a: [issue])
    monkeypatch.setattr(sys, "argv", ["audit", "--project-ids", "keep"])
    assert audit.main() == 0
    return sent


def test_issue_moved_into_ccw_crm_after_the_query_is_not_written(monkeypatch):
    audit = load()
    assert _write_run(audit, monkeypatch, {"id": CCW_CRM.upper()}) == []


def test_issue_whose_project_cannot_be_read_is_not_written(monkeypatch):
    audit = load()
    assert _write_run(audit, monkeypatch, RuntimeError("linear down")) == []
    assert _write_run(audit, monkeypatch, None) == []


def test_issue_still_in_an_audited_project_is_written(monkeypatch):
    audit = load()
    assert _write_run(audit, monkeypatch, {"id": "KEEP"}) != []


def test_issue_moved_into_ccw_crm_between_two_mutations_gets_no_second_write(monkeypatch):
    audit = load()
    sent = _write_run(audit, monkeypatch, [{"id": "keep"}, {"id": CCW_CRM}, {"id": CCW_CRM}])
    assert sent == ["issueAddLabel"]
