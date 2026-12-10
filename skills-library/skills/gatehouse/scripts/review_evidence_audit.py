#!/usr/bin/env python3
"""Read-only, conservative review evidence audit. Never a release receipt.

Checks a schema-2 report against a local repository's exact base and HEAD.
Every unread file is surfaced as HOLD, including generated files: their treatment
belongs to the existing release policy, not this advisory tool.
"""
import argparse
import json
import subprocess
from pathlib import Path


def git(repo, *args):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return result.stdout


def audit(repo, report, base_ref):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    base = git(repo, "rev-parse", "--verify", "--end-of-options",
               base_ref + "^{commit}").decode().strip()
    changed = set(git(repo, "diff", "--name-only", "--no-renames", "-z",
                      base, head, "--").decode().rstrip("\0").split("\0")) - {""}
    problems = []
    if git(repo, "status", "--porcelain", "--untracked-files=normal").strip():
        problems.append("Working tree is dirty; report cannot cover local changes.")
    if not changed:
        problems.append("No changed files between the selected base and HEAD.")
    if type(report.get("schema")) is not int or report.get("schema") != 2:  # 2.0 and True are not 2
        problems.append("Expected the existing schema-2 review report.")
    if report.get("head_sha") != head or report.get("base_sha") != base:
        problems.append("Report base/head does not match the selected repository state.")
    if report.get("verdict") != "PASS" or report.get("blocking_findings") != []:
        problems.append("Report does not declare PASS with zero blocking findings.")
    reviewer = report.get("reviewer_agent")
    implementer = report.get("implementation_agent")
    if (not isinstance(reviewer, str) or not reviewer.strip()
            or not isinstance(implementer, str) or not implementer.strip()
            or reviewer.strip().casefold() == implementer.strip().casefold()):
        problems.append("Distinct reviewer and implementer declarations are required.")
    session = report.get("reviewer_session_id")
    if not isinstance(session, str) or not session.strip():
        problems.append("Reviewer session declaration is missing.")
    coverage = report.get("coverage")
    if not isinstance(coverage, dict):
        coverage = {}
        problems.append("Coverage object is missing or malformed.")
    reviewed = coverage.get("reviewed")
    skipped = coverage.get("not_reviewed")
    if not isinstance(reviewed, list) or any(
            not isinstance(p, str) or not p for p in reviewed):
        reviewed = []
        problems.append("Reviewed paths are missing or malformed.")
    if not isinstance(skipped, list):
        skipped = []
        problems.append("Unread paths list is missing or malformed.")
    unread = []
    for entry in skipped:
        if (not isinstance(entry, dict) or not isinstance(entry.get("path"), str)
                or not entry["path"] or not isinstance(entry.get("reason"), str)
                or not entry["reason"].strip()):
            problems.append("An unread path declaration is malformed.")
        else:
            unread.append(entry["path"])
    if len(reviewed) != len(set(reviewed)) or len(unread) != len(set(unread)):
        problems.append("Duplicate coverage declarations.")
    if set(reviewed) & set(unread):
        problems.append("A file is declared both reviewed and unread.")
    accounted = set(reviewed) | set(unread)
    missing = sorted(changed - accounted)
    foreign = sorted(accounted - changed)
    if missing:
        problems.append("Changed files missing from the review coverage.")
    if foreign:
        problems.append("Coverage names files outside the selected diff.")
    if unread:
        problems.append("Declared unread files require resolution under the release policy.")
    return {
        "status": "HOLD" if problems else "NO_GAPS_IN_CHECKED_FIELDS",
        "base_sha": base, "head_sha": head, "changed_files": sorted(changed),
        "unread_files": sorted(unread), "missing_files": missing,
        "foreign_files": foreign, "problems": problems,
        "limits": "Advisory local audit only. Does not attest actual reading, reviewer "
                  "independence, report authenticity, test results, live GitHub state, "
                  "deployment or release authority. Never replaces the release gate.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text(encoding="utf-8-sig"))
        if not isinstance(report, dict):
            raise ValueError("Report must be a JSON object")
        result = audit(args.repo, report, args.base)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        # Do not echo provider output, reports or credentials on errors.
        print(json.dumps({"status": "HOLD", "error_type": type(error).__name__,
                          "message": "Cannot establish review evidence from these inputs."}))
        return 2
    print(json.dumps(result, indent=2))
    return 2 if result["status"] == "HOLD" else 0


if __name__ == "__main__":
    raise SystemExit(main())
