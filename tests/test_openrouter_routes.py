"""OpenRouter appears in this repository only where the founder allows it (UNI-3841, 10/12/2026).

The founder allows OpenRouter for two uses only: code-review corroboration with Kimi and
DeepSeek at $5/day, and CARSI course research at $20/day. Binding text: skills-library
skills/context-cockpit/references/founder-rule-background.md, "Binding text of the
20/11/2026 rules". Every other model call runs on a subscription CLI (`claude`, `codex`).
This is the Pi-Dev-Ops counterpart of skills-library UNI-3835 tests/test_openrouter_routes.py.

WHY AN ALLOW-LIST WITH LINE FINGERPRINTS. A route can be code, a workflow secret, a plist,
an env-sync script or prose ("the fallback is OpenRouter"). Recognising "routes" by pattern
does not converge. So this test lists every tracked file that may name OpenRouter at all,
says why, and pins the exact lines that name it: their count and a SHA-256 fingerprint of
their text. A new file that names OpenRouter fails. A new, removed or reworded line in a
listed file fails too, so a "no-route" line cannot quietly become a route. Whoever changes
such a line updates this list, where a reviewer sees the decision. Print current values with
`python tests/test_openrouter_routes.py --print-pins`. Spellings matched: OpenRouter, Open
Router, open-router, open_router, OPENROUTER_API_KEY.

Uses:
  review            the approved code-review corroboration lane (none in this repo today)
  carsi-research    the approved CARSI course research use (none in this repo today)
  gated             code that would call OpenRouter but is refused at run time by
                    app.server.provider_policy.require_transport. These files are frozen
                    (.github/frozen-paths.txt) or wired to frozen files; their deletion is
                    UNI-3842. test_policy_gate_refuses_openrouter below proves the refusal.
  margot-exception  the one use the policy still admits (role margot.casual on two ":free"
                    models, ruling of 21/10/2026). Not one of the two approved uses; the
                    founder decision is UNI-3842.
  no-route          names OpenRouter but sends no work there: a rule, a ban, a guard, a
                    test fixture, a dated note, a generated cache or a vendored record
"""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openrouter_allow_list import ALLOWED  # noqa: E402

pytestmark = pytest.mark.library_scan

ROOT = Path(__file__).resolve().parents[1]
# The test and its data file name the gateway in paths and patterns; both are
# reviewed with every change to the list, so they are not listed in it.
SELF = {"tests/test_openrouter_routes.py", "tests/openrouter_allow_list.py"}
PATTERN = re.compile(r"open[\s_-]*router", re.I)
# library-mirror: a file in the pinned skills-library/ copy. It changes only by
# scripts/sync_skills_library.py from a skills-library commit (MANIFEST.json holds its
# sha256), so its routes are removed in skills-library (UNI-3835) and then re-synced.
USES = {"review", "carsi-research", "gated", "margot-exception", "no-route", "library-mirror"}



def tracked_files(root=ROOT):
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p and p not in SELF]


def read_tree(root=ROOT):
    for rel in tracked_files(root):
        p = root / rel
        if p.is_file():
            yield rel, p.read_bytes().decode("utf-8", errors="replace")


def mention_lines(files):
    """files: iterable of (repo-relative path, text). Returns {path: [lines naming OpenRouter]}."""
    found = {}
    for rel, text in files:
        lines = [line for line in text.splitlines() if PATTERN.search(line)]
        if lines:
            found[rel] = lines
    return found


def fingerprint(lines):
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16]


def violations(found, allowed=ALLOWED):
    problems = []
    for rel, lines in sorted(found.items()):
        if rel not in allowed:
            problems.append(f"{rel}: names OpenRouter on {len(lines)} line(s) and is not on the allow-list")
            continue
        use, n, digest, _ = allowed[rel]
        if (n, digest) != (len(lines), fingerprint(lines)):
            problems.append(f"{rel}: the lines naming OpenRouter changed ({len(lines)} line(s), "
                            f"fingerprint {fingerprint(lines)}; the allow-list pins {n}, {digest} "
                            f"as {use}). Re-classify the file before updating its entry")
    for rel in sorted(set(allowed) - set(found)):
        problems.append(f"{rel}: on the allow-list but names OpenRouter nowhere; remove the entry")
    return problems


def _with(rel, change):
    """The tracked tree with one file's text changed in memory. The real file is never touched."""
    tree = list(read_tree())
    if rel not in {r for r, _ in tree}:
        tree.append((rel, ""))
    return [(r, change(t)) if r == rel else (r, t) for r, t in tree]


@pytest.fixture(scope="module")
def tree():
    return list(read_tree())


def test_allow_list_entries_are_well_formed():
    for rel, (use, n, digest, why) in ALLOWED.items():
        assert use in USES, rel
        assert n > 0, rel
        assert re.fullmatch(r"[0-9a-f]{16}", digest), rel
        assert why.strip(), rel


def test_scan_sees_known_files(tree):
    # Positive control: an empty or misdirected scan would pass every other test.
    found = mention_lines(tree)
    assert "app/server/provider_policy.py" in found
    assert "app/server/provider_openrouter.py" in found
    assert len(tree) > 1000


def test_tree_matches_the_allow_list(tree):
    problems = violations(mention_lines(tree))
    assert problems == [], "\n" + "\n".join(problems)


def test_a_planted_route_in_a_new_file_fails():
    planted = _with("scripts/planted_route.py",
                    lambda _t: 'URL = "https://openrouter.ai/api/v1/chat/completions"\n')
    problems = violations(mention_lines(planted))
    assert any(p.startswith("scripts/planted_route.py: names OpenRouter") for p in problems)


def test_a_route_planted_in_a_listed_file_fails():
    rel = "app/server/model_fabric.py"
    planted = _with(rel, lambda t: t + '\nFALLBACK = "openrouter/vendor/new-model"\n')
    problems = violations(mention_lines(planted))
    assert any(p.startswith(f"{rel}: the lines naming OpenRouter changed") for p in problems)


def test_a_reworded_line_with_the_same_count_fails():
    rel = "skills/boardroom/SKILL.md"
    if rel not in ALLOWED:  # the boardroom skill names no gateway at all
        rel = "app/server/provider_whisper.py"
    planted = _with(rel, lambda t: t.replace("openrouter", "openrouter ", 1)
                    .replace("OpenRouter", "OpenRouter ", 1))
    problems = violations(mention_lines(planted))
    assert any(p.startswith(f"{rel}: the lines naming OpenRouter changed") for p in problems)


def test_removed_routes_stay_removed(tree):
    """UNI-3841: these files carried live routes and now name the gateway nowhere."""
    found = mention_lines(tree)
    for rel in ("scripts/weekly_enhancement_loop.py",
                ".github/workflows/weekly-enhancement-loop.yml",
                "scripts/launchd/com.piceo.weekly-enhancement-loop.plist",
                "scripts/hermes_model_chain_health.py",
                "scripts/sync_app_env_from_railway.sh",
                "scripts/sync_app_env_from_vercel.sh",
                "app/server/routes/delegate.py",
                "skills/boardroom/SKILL.md",
                "skills/weekly-enhancement-loop/SKILL.md",
                "skills/pi-dev-ops-model-farm/SKILL.md"):
        assert rel not in found, rel
    assert not (ROOT / "scripts" / "dspy_pov.py").exists()


def test_library_mirror_use_is_only_for_the_pinned_copy():
    """The library-mirror use cannot excuse a route outside skills-library/, and every
    file it excuses is one the sync manifest pins byte for byte."""
    import json

    pinned = json.loads((ROOT / "skills-library" / "MANIFEST.json").read_text(encoding="utf-8"))
    files = pinned.get("files") or {}
    for rel, (use, _n, _digest, _why) in ALLOWED.items():
        if use != "library-mirror":
            continue
        assert rel.startswith("skills-library/skills/"), rel
        assert rel.removeprefix("skills-library/skills/") in files, rel


ROLES = ("boardroom_panellist_primary", "boardroom_panellist_secondary", "boardroom_synthesis",
         "boardroom_escalation", "planner", "generator", "monitor", "gather", "research", None)


@pytest.mark.parametrize("role", ROLES)
def test_policy_gate_refuses_openrouter(role):
    """Every gated file depends on this refusal; the margot.casual exception is UNI-3842."""
    from app.server.provider_policy import ProviderPolicyError, require_transport

    for model in (None, "nvidia/nemotron-3-super-120b-a12b:free", "anthropic/claude-sonnet-5"):
        with pytest.raises(ProviderPolicyError):
            require_transport("openrouter", role=role, model_id=model)


if __name__ == "__main__" and "--print-pins" in sys.argv:
    for rel, lines in sorted(mention_lines(read_tree()).items()):
        print(f'    "{rel}": ({len(lines)}, "{fingerprint(lines)}"),')
