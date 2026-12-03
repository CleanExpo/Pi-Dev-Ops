"""Per-project scan summary for ProjectScanner.get_health_summary.

The summary feeds the Mission Control project cards. Two rules keep a card honest:

- `finished_at` is the OLDEST finish time among the scans behind `overall_health`,
  so a score is only ever as fresh as its stalest input. Any undated input makes
  it None ("scan date unknown"), never a guess.
- A scan whose `error` is set crashed: it found nothing because it ran nothing.
  It is left out of `scores` and reported in `scan_errors`, so the card shows
  the score UNAVAILABLE, never a clean 100. An unreadable record (half-written,
  not a JSON object, or with no `findings` list) is reported the same way,
  never silently dropped or scored.
- `deploy_check` passes through the last deployment_health record the scanner
  already wrote. It makes no HTTP call. No record is None ("not tracked"); an
  unreadable record is an error, never "no issues".
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SCAN_TYPES = ("security", "code_quality", "dependencies", "deployment_health")
DEPLOY_SCAN = "deployment_health"
UNREADABLE = "deploy check record unreadable"
SCAN_UNREADABLE = "scan record unreadable"

ScoreFn = Callable[[str, list[dict[str, Any]]], int]


def _latest(result_dir: Path, scan_type: str) -> Path | None:
    files = sorted(result_dir.glob(f"*-{scan_type}.json")) if result_dir.exists() else []
    return files[-1] if files else None


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("scan record unreadable %s: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def findings_list(data: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The record's findings when every entry is an object, else None (unreadable).

    The one owner of this rule: the health summary and the findings drill-down both
    call it, so a record like {"findings": [null]} is reported, never scored or crashed on.
    """
    raw = data.get("findings")
    if not isinstance(raw, list) or not all(isinstance(f, dict) for f in raw):
        return None
    return raw


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def oldest_finished_at(records: list[dict[str, Any]]) -> str | None:
    """Oldest `finished_at` across records; None if empty or any record is undated."""
    stamps = [(_parse_time(r.get("finished_at")), r.get("finished_at")) for r in records]
    if not stamps or any(parsed is None for parsed, _ in stamps):
        return None
    return min(stamps, key=lambda pair: pair[0])[1]


def deploy_check(result_dir: Path) -> dict[str, Any] | None:
    """The last recorded deployment_health scan, or None when none was ever recorded."""
    path = _latest(result_dir, DEPLOY_SCAN)
    if path is None:
        return None
    data = _read(path)
    if data is None:
        return {"finished_at": None, "error": UNREADABLE, "findings": []}
    findings = data.get("findings") if isinstance(data.get("findings"), list) else []
    return {
        "finished_at": data.get("finished_at") if _parse_time(data.get("finished_at")) else None,
        "error": str(data.get("error") or ""),
        "findings": [
            {"severity": str(f.get("severity", "")), "title": str(f.get("title", ""))}
            for f in findings if isinstance(f, dict)
        ],
    }


def summarise_project(proj: dict[str, Any], result_dir: Path, score_of: ScoreFn) -> dict[str, Any]:
    """One summary row: scores, findings counts, scan date, deployments and deploy check."""
    scores: dict[str, int] = {}
    findings_count: dict[str, int] = {}
    used: list[dict[str, Any]] = []
    scan_errors: dict[str, str] = {}
    for scan_type in SCAN_TYPES:
        path = _latest(result_dir, scan_type)
        if path is None:
            continue
        data = _read(path)
        if data is None:
            scan_errors[scan_type] = SCAN_UNREADABLE
            continue
        if data.get("error"):
            scan_errors[scan_type] = str(data["error"])
            continue
        raw = findings_list(data)
        if raw is None:
            scan_errors[scan_type] = SCAN_UNREADABLE
            continue
        findings_count[scan_type] = len(raw)
        scores[scan_type] = score_of(scan_type, raw)
        used.append(data)
    return {
        "project_id": proj["id"],
        "repo": proj["repo"],
        # No usable scan means no score (RA-8864): never a default 100 that reads as healthy.
        "overall_health": int(sum(scores.values()) / len(scores)) if scores else None,
        "scores": scores,
        "findings_count": findings_count,
        "deployments": proj.get("deployments", {}),
        "scan_errors": scan_errors,
        "finished_at": oldest_finished_at(used),
        "deploy_check": deploy_check(result_dir),
    }
