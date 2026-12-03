"""RA-8864 discovery: a malformed or crashed scan record is reported, never scored or crashed on.

Two readers share one rule (scan_summary.findings_list): the health summary and the
findings drill-down. Before the fix, {"findings": [null]} raised AttributeError in the
scorer and a 500 from GET /api/projects/{id}/findings, and a crashed scan's drill-down
read as an empty, clean scan.
"""

import json
from pathlib import Path

from app.server.routes.scan_monitor import _scan_entry
from app.server.scan_summary import SCAN_UNREADABLE, summarise_project

PROJECT = {"id": "demo", "repo": "CleanExpo/Demo", "deployments": {}}


def _score_like_scanner(scan_type: str, findings: list) -> int:
    """Calls f.get on every finding, as the real scanner scorer does."""
    return 100 - sum(10 for f in findings if f.get("severity") == "high")


def _write(path: Path, body: object) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body))
    return str(path)


def test_summary_reports_a_null_finding_as_unreadable(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write(root / "2026-12-03-security.json", {"findings": [None]})
    row = summarise_project(PROJECT, root, _score_like_scanner)
    assert row["overall_health"] is None
    assert row["scan_errors"] == {"security": SCAN_UNREADABLE}


def test_drilldown_reports_a_null_finding_instead_of_crashing(tmp_path: Path) -> None:
    path = _write(tmp_path / "2026-12-03-security.json", {"findings": [None]})
    scan, findings = _scan_entry("security", path)
    assert scan == {"scan_type": "security", "error": SCAN_UNREADABLE}
    assert findings == []


def test_drilldown_reports_a_crashed_scan_not_a_clean_one(tmp_path: Path) -> None:
    path = _write(tmp_path / "2026-12-03-security.json", {"error": "git clone failed", "findings": []})
    scan, findings = _scan_entry("security", path)
    assert scan == {"scan_type": "security", "error": "git clone failed"}
    assert findings == []


def test_drilldown_still_returns_real_findings(tmp_path: Path) -> None:
    path = _write(tmp_path / "2026-12-03-security.json", {
        "finished_at": "2026-12-03T00:00:00+00:00", "health_score": 90,
        "findings": [{"severity": "high", "title": "Leaked token"}],
    })
    scan, findings = _scan_entry("security", path)
    assert scan["finding_count"] == 1 and "error" not in scan
    assert findings[0]["title"] == "Leaked token" and findings[0]["severity"] == "high"
