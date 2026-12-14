"""RA-9121 scope check: fails if the branch changes a file outside the slice."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
ALLOWED = re.compile(
    r"^(app/server/idea_pipeline/|app/server/routes/idea_pipeline\.py$|scripts/idea_pipeline\.py$"
    r"|dashboard/components/control/IdeaPipelinePanel\.tsx$"
    r"|dashboard/components/control/idea-pipeline-panel\.module\.css$"
    r"|dashboard/lib/control/idea-pipeline\.ts$|dashboard/lib/boards/sources/validate-proxy\.ts$"
    r"|dashboard/__tests__/idea-pipeline-panel(\.test\.tsx|-go\.test\.tsx|-fixtures\.ts)$"
    r"|tests/test_idea_|tests/idea_go_fakes\.py$|tests/test_w1b_mesh_go\.py$"
    r"|\.claude/done/)"
)


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout


base = git("merge-base", "HEAD", "origin/main").strip()
changed = [p for p in git("diff", "--name-only", base, "HEAD").splitlines() if p]
bad = [p for p in changed if not ALLOWED.match(p)]
if bad:
    print("outside scope:", *bad, sep="\n  ")
    sys.exit(1)
if not any(p.startswith("app/server/idea_pipeline/") for p in changed):
    print("no product change committed yet")
    sys.exit(1)
print(f"in scope: {len(changed)} files")
