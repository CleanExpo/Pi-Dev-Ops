"""mesh/repo_guard.py — is this runner's default repo actually this project?

`mesh/runner.py` resolves every claim without an explicit `repo_dir` against
`DEFAULT_REPO_DIR`, which is `MESH_REPO_DIR` or, failing that, the checkout the
runner ships in. Honouring the variable is deliberate: `bootstrap.sh` sets it in
the launchd plist, and a relocated runner needs it.

Silently INHERITING it is the failure mode (RA-7375). On one node it was
exported into the ambient session pointing at a foreign Codex worktree on an
external volume, so every default-routed claim would have run there — and until
RA-7394 was fixed, been claimed, failed, and never reported.

RUNTIME CANNOT TELL DELIBERATE FROM INHERITED. That was established while fixing
RA-7370, and no test can separate them either: the process sees one environment
variable with no provenance. What it CAN tell is whether the path is a checkout
of the same project the runner itself ships in, and that stands in for intent —
a deliberate relocation points at a clone of this repo; an inherited path
usually does not.

The authority is the runner's own checkout's `origin`, not a hardcoded name, so
the check is self-describing and keeps working on a fork or a rename.

Extracted from runner.py rather than added to it: that file was under the
300-line convention and this would have pushed it over, and the repo's rule is
to extract rather than baseline a new offender.
"""
from __future__ import annotations

import importlib.util
import os
import re
import string
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

_SCP_REMOTE = re.compile(r"(?:[^/@]+@)?([^:/\s]+):(.+)")
_HOSTED_SCHEMES = {"http", "https", "ssh", "git"}
_OWNER = Path(__file__).resolve().parents[1] / "app" / "server" / "hands_off_repos.py"
_REFUSED_DIR = "hands-off-repo-refused"  # never created, so the runner reports "repo missing"


def _load_owner():
    """The server's hands-off rule, read from this checkout (UNI-3772). Unloadable raises."""
    spec = importlib.util.spec_from_file_location("mesh_hands_off_repos", _OWNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hands_off = _load_owner()


def git_origin(repo: Path) -> str:
    """The stored local `origin` URL, or "" when there is none to read.

    Reads `git config --local --get remote.origin.url`, not `git remote
    get-url`. get-url applies insteadOf, which can rewrite the spelling or
    inject a credential before the guard sees it (UNI-2644).
    """
    out = subprocess.run(
        ["git", "-C", str(repo), "config", "--local", "--get", "remote.origin.url"],
        capture_output=True, text=True, check=False,
    )
    if getattr(out, "returncode", 1) != 0:
        return ""
    return (getattr(out, "stdout", "") or "").strip()


def canonical_origin(value: str) -> str:
    """Same hosted repository, same identity — protocol and `.git` do not count.

    http(s), ssh://, and git@host:path collapse to host/owner/repo. file://
    and other local forms stay verbatim, so `.git` remains significant there.
    """
    raw = (value or "").strip()
    if not raw:
        return ""
    return _hosted_identity(raw) or raw


def _strip_git_suffix(path: str) -> str:
    """Drop a trailing `.git` after trimming slashes. Local file paths skip this."""
    path = path.strip("/")
    return path[:-4] if path.endswith(".git") else path


def _hosted_identity(value: str) -> str:
    """host/owner/repo for a hosted remote, else '' so the raw spelling is kept."""
    return _scp_identity(value) or _url_identity(value)


def _scp_identity(value: str) -> str:
    """git@host:path / host:owner/repo → host/owner/repo. Else ''."""
    if "://" in value:
        return ""
    match = _SCP_REMOTE.fullmatch(value)
    if not match:
        return ""
    host, path = match.group(1).lower(), match.group(2)
    if "@" not in value and "/" not in path:
        return ""
    path = _strip_git_suffix(path)
    return f"{host}/{path}" if path else ""


def _url_identity(value: str) -> str:
    """http(s)/ssh/git URL → host/owner/repo. file:// and unknowns stay ''."""
    parsed = urlsplit(value)
    if parsed.scheme not in _HOSTED_SCHEMES or not parsed.hostname:
        return ""
    path = _strip_git_suffix(unquote(parsed.path))
    return f"{parsed.hostname.lower()}/{path}" if path else ""


def repo_dir_problem(default_repo_dir: Path, own_repo: Path) -> str:
    """Why `default_repo_dir` must not be trusted, or "" when it is sound.

    Takes both paths rather than reading module state, so it can be reasoned
    about and tested without loading the runner.
    """
    target = Path(default_repo_dir).expanduser().resolve()
    own = Path(own_repo).resolve()
    if target == own:
        return ""
    if not (target / ".git").exists():
        return f"MESH_REPO_DIR={target} is not a git checkout"
    mine = git_origin(own)
    if not mine:
        return f"cannot read this checkout's origin at {own}, so {target} cannot be validated"
    theirs = git_origin(target)
    if canonical_origin(theirs) != canonical_origin(mine):
        return f"MESH_REPO_DIR={target} has origin {theirs or '(none)'}, expected {mine}"
    return ""


def windows_drive_roots() -> list[Path]:
    """Every existing drive root (`C:\\`, `D:\\`, ...) on Windows; [] elsewhere."""
    if os.name != "nt":
        return []
    roots = []
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\")
        try:
            if root.is_dir():
                roots.append(root)
        except OSError:  # an empty card reader or a dead network drive
            continue
    return roots


def repo_roots(env_value: str, home: Path | None = None,
               drives: list[Path] | None = None) -> list[Path]:
    """Where to look for other repos' checkouts, in order (RA-8096).

    `MESH_REPOS_ROOT` is a path LIST (`os.pathsep`-separated). Unset, the runner
    searches home, then every Windows drive root: on Phill_Desktop the product
    checkouts are `D:\\RestoreAssist` and so on, nothing set the variable, and
    42 claims failed "repo missing". Searching more roots cannot build in the
    wrong repo, because `repo_dir_for` still accepts only a matching `origin`.
    """
    given = [Path(p).expanduser() for p in env_value.split(os.pathsep) if p.strip()]
    if given:
        return given
    home = Path.home() if home is None else home
    return [home, *(windows_drive_roots() if drives is None else drives)]


def repo_dir_for(slug: str, default_repo_dir: Path, repos_root) -> Path:
    """The checkout to build `slug` (owner/name) in — never a different repository.

    W1b: autonomy-lane claims name their project's repo. The runner's default
    checkout is used only when its own origin IS that repo; otherwise the
    checkout is `<root>/<name>` for the first root in `repos_root` (one path or
    a list) whose clone has a matching origin. Anything else returns a path with
    no `.git`, so the runner fails the claim with "repo missing" instead of
    building one project's ticket in another's code.
    """
    want = f"github.com/{slug.strip().strip('/')}".lower()
    default = Path(default_repo_dir).expanduser().resolve()
    if hands_off.is_hands_off(slug):  # before any checkout's origin is read
        return default / _REFUSED_DIR
    if canonical_origin(git_origin(default)).lower() == want:
        return default
    roots = [repos_root] if isinstance(repos_root, (str, Path)) else list(repos_root)
    name = slug.rsplit("/", 1)[-1]
    candidates = [Path(root).expanduser().resolve() / name for root in roots]
    for candidate in candidates:
        if (candidate / ".git").exists() and canonical_origin(git_origin(candidate)).lower() == want:
            return candidate
    return candidates[0] / f"not-a-checkout-of-{slug.replace('/', '-')}"


def _origin_refused(path: Path) -> bool:
    """True when `path`'s stored origin is hands-off, or git cannot be run to read it.

    A config git itself rejects reads as no origin; `git worktree add` fails on
    it too. Never raises on a failure: run_claim resolves the directory before
    its try block, so an escaping error would leave the claim open.
    """
    try:
        marker = path / ".git"
        if not (marker.is_file() or (marker / "config").is_file()):
            return False  # no stored config, so no origin to read
        return hands_off.is_hands_off(git_origin(path))
    except Exception:  # noqa: BLE001 — an origin that cannot be read is not cleared
        return True


def clone_refused(path: Path) -> bool:
    """True when nothing may be written in the clone at `path`: its folder or stored
    origin is hands-off, or git cannot be run to read that origin."""
    return hands_off.is_hands_off(path) or _origin_refused(path)


def claim_names_hands_off(claim: dict) -> bool:
    """True when anything the claim says leads to a hands-off repository: its `repo`,
    its `repo_dir`, or a `repo:` override in its labels or description. Reads the claim
    only, runs no git, and a claim that cannot be read is not cleared. Never raises."""
    try:
        return (hands_off.ticket_is_hands_off(claim, claim.get("repo"))
                or hands_off.is_hands_off(claim.get("repo_dir")))
    except Exception:  # noqa: BLE001 — unreadable is refused, and the claim still ends
        return True


def claim_repo_dir(claim: dict, default_repo_dir: Path, repos_root) -> Path:
    """Where to build a claim. A hands-off repository yields a path with no `.git`.

    A claim naming `repo` and no `repo_dir` is resolved by slug. An explicit
    `repo_dir` is trusted for location only: its claim, folder name and origin
    must all be clear of the hands-off list.
    """
    slug, explicit = claim.get("repo"), claim.get("repo_dir")
    if slug and not explicit:
        return repo_dir_for(slug, default_repo_dir, repos_root)
    path = Path(explicit or str(default_repo_dir)).expanduser().resolve()
    if hands_off.is_hands_off(slug) or clone_refused(path):
        return path / _REFUSED_DIR
    return path
