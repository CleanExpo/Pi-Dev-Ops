"""The one owner of the hands-off repository rule (UNI-3772).

Founder rule of 13/11/2026: no agent changes the repositories listed below.
Every executor asks here; nobody keeps a second copy of the names. Only the
founder lifts the rule, in writing, and this list is where that shows.

Standard library only and no relative imports: ``mesh/repo_guard.py`` loads
this file by path, from a runner that does not have the server installed.

A repository is matched on its name alone, any owner, any case, with or without
``.git``, so a fork or a differently spelled remote is refused too.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

HANDS_OFF_NAMES = frozenset({"ccw-crm", "ccw-warehouse"})
REFUSAL = "hands-off-repo"
_OVERRIDE = "repo:"
_SEPARATORS = re.compile(r"[/\\:]")


def repo_name(ref: object) -> str:
    """The bare, lower-case repository name in a slug, URL, scp remote or path."""
    text = str(ref or "").strip().rstrip("/\\")
    return _SEPARATORS.split(text)[-1].lower().removesuffix(".git")


def is_hands_off(ref: object) -> bool:
    return repo_name(ref) in HANDS_OFF_NAMES


def _ticket_refs(issue: Mapping[str, Any]) -> list[str]:
    """Every repository a ticket names: ``repo:`` labels and lines, and the poller's annotation."""
    nodes = (issue.get("labels") or {}).get("nodes") or []
    texts = [str(n.get("name") or "") for n in nodes if isinstance(n, Mapping)]
    texts += str(issue.get("description") or "").splitlines()
    named = [t[len(_OVERRIDE):] for t in texts if t.startswith(_OVERRIDE)]
    return [*named, str(issue.get("_repo_url") or "")]


def ticket_is_hands_off(issue: Mapping[str, Any], project_repo: object = "") -> bool:
    """True when the ticket's project repository, or any repository it names, is hands-off."""
    return any(is_hands_off(ref) for ref in [project_repo, *_ticket_refs(issue)])
