"""RA-8864: a project with no usable scan has no overall score, never a clean 100.

The projects page showed 100/100 with a green dot for every project whose four
columns read "not scanned", and averaged that 100 into the portfolio score.
The 100 came from summarise_project's default for an empty score map.
"""

import json
from pathlib import Path

from app.server.scan_summary import summarise_project

PROJECT = {"id": "demo", "repo": "CleanExpo/Demo", "deployments": {}}


def _score(scan_type: str, findings: list) -> int:
    return 100 - 10 * len(findings)


def _write(root: Path, name: str, body: object) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(json.dumps(body))


def test_no_scan_at_all_has_no_overall_score(tmp_path: Path) -> None:
    row = summarise_project(PROJECT, tmp_path / "demo", _score)
    assert row["scores"] == {}
    assert row["overall_health"] is None


def test_every_scan_crashed_has_no_overall_score(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write(root, "2026-12-03-security.json", {"error": "git clone failed", "findings": []})
    _write(root, "2026-12-03-code_quality.json", {"error": "git clone failed", "findings": []})
    row = summarise_project(PROJECT, root, _score)
    assert row["overall_health"] is None
    assert set(row["scan_errors"]) == {"security", "code_quality"}


def test_a_measured_scan_still_gives_its_average(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write(root, "2026-12-03-security.json", {"findings": [{}, {}]})
    _write(root, "2026-12-03-code_quality.json", {"findings": []})
    row = summarise_project(PROJECT, root, _score)
    assert row["scores"] == {"security": 80, "code_quality": 100}
    assert row["overall_health"] == 90
