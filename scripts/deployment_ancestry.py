"""Is the served revision a newer commit on main that contains the expected one? (RA-8732)

Two merges seconds apart leave production on the second commit before the first
commit's smoke job looks. GitHub's compare API says whether the second contains
the first. Anything unreadable, older, diverged or not on main is "no".
"""
from __future__ import annotations

import json
import re
import urllib.request
from collections.abc import Callable

_API = "https://api.github.com/repos/{repo}/compare/{base}...{head}?per_page=1"


def newer_on_main(
    repo: str, token: str, *, open_url: Callable = urllib.request.urlopen,
) -> Callable[[str, str], bool]:
    """Return check(expected, observed): True only for a descendant of expected on main."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+/(?!\.+$)[A-Za-z0-9._-]+", repo):
        raise ValueError("--accept-newer needs a repository as owner/name")
    not_newer: set[tuple[str, str]] = set()

    def status(base: str, head: str) -> str | None:
        request = urllib.request.Request(
            _API.format(repo=repo, base=base, head=head),
            headers={"Accept": "application/vnd.github+json"},
        )
        if token:
            # Unredirected: the token is never forwarded to another host.
            request.add_unredirected_header("Authorization", f"Bearer {token}")
        try:
            with open_url(request, timeout=15) as response:
                payload = json.loads(response.read())
        except (OSError, ValueError):
            return None
        value = payload.get("status") if isinstance(payload, dict) else None
        return value if isinstance(value, str) else None

    def check(expected: str, observed: str) -> bool:
        pair = (expected, observed)
        if pair in not_newer:
            return False
        relation = status(expected, observed)
        if relation in ("behind", "diverged", "identical"):
            not_newer.add(pair)  # commits do not move, so this answer is final
        if relation != "ahead":
            return False
        return status(observed, "main") in ("ahead", "identical")

    return check
