"""The one owner of the hands-off repository rule (UNI-3772).

Founder rule of 13/11/2026: no agent changes the repositories listed below.
Every executor asks here; nobody keeps a second copy of the names. Only the
founder lifts the rule, in writing, and this list is where that shows.

Standard library only and no relative imports: ``mesh/repo_guard.py`` loads
this file by path, from a runner that does not have the server installed.

A repository is matched on its name alone, any owner, any case, with or without
``.git``, so a fork or a differently spelled remote is refused too. A reference is
percent-decoded first, and ANY segment of it may be that name: a URL with a trailing
path, the wiki repository, an API URL and a folder inside a clone all lead to the
same repository. Not covered: a rename on the host, which redirects to a new name,
and an API URL that names the repository by number.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote

HANDS_OFF_NAMES = frozenset({"ccw-crm", "ccw-warehouse"})
REFUSAL = "hands-off-repo"
_OVERRIDE = "repo:"
_SEPARATORS = re.compile(r"[/\\:?#]")
_DECODE_ROUNDS = 8


def _decoded(text: str) -> str | None:
    """`text` with every layer of percent-encoding removed, or None when there are too many."""
    for _ in range(_DECODE_ROUNDS):
        plain = unquote(text)
        if plain == text:
            return text
        text = plain
    return None


def _name(segment: str) -> str:
    return segment.strip().lower().removesuffix(".git").removesuffix(".wiki")


def is_hands_off(ref: object) -> bool:
    """True when a slug, URL, scp remote or path leads to a hands-off repository.

    A reference too deeply encoded to read is not cleared. Decoding comes before
    splitting, because an encoded slash is a separator once it is read.
    """
    text = _decoded(str(ref or ""))
    if text is None:
        return True
    return any(_name(segment) in HANDS_OFF_NAMES for segment in _SEPARATORS.split(text))


def _ticket_refs(issue: Mapping[str, Any]) -> list[str]:
    """Every repository a ticket names: ``repo:`` labels and lines, and the poller's annotation.

    Reads an override exactly as ``autonomy._extract_repo_url`` and the webhook parser
    do. Labels come as a tracker's ``{"nodes": [...]}`` or as a mesh claim's list.
    """
    labels = issue.get("labels") or []
    nodes = (labels.get("nodes") or []) if isinstance(labels, Mapping) else labels
    texts = [str((n.get("name") or "") if isinstance(n, Mapping) else n) for n in nodes]
    texts += str(issue.get("description") or "").splitlines()
    named = [t.replace(_OVERRIDE, "").strip() for t in texts if t.startswith(_OVERRIDE)]
    return [*named, str(issue.get("_repo_url") or "")]


def ticket_is_hands_off(issue: Mapping[str, Any], project_repo: object = "") -> bool:
    """True when the ticket's project repository, or any repository it names, is hands-off."""
    return any(is_hands_off(ref) for ref in [project_repo, *_ticket_refs(issue)])
