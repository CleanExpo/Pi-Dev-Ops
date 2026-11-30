"""RA-8729: one repair re-ask when the planner's JSON reply does not parse.

Production, 30/11/2026, session 9939520bcfa7: the first planning call after
RA-7593 deployed returned a plan with one malformed string
(``Expecting ',' delimiter: line 59 column 787``). `_phase_plan` made one call
and one ``json.loads``, so a single bad character blocked the build, and the
log kept only the first 200 characters, so the fault could not be seen.

This module owns the parse. A reply that does not parse gets exactly one
re-ask carrying the parser error and the reply itself. A second bad reply, or
a re-ask that fails, still blocks. Nothing here judges the plan: confidence,
units and the 70% floor are checked afterwards exactly as for a first reply.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable

_log = logging.getLogger("pi-ceo.sessions")

ERROR_WINDOW_CHARS = 200
REPAIR_REPLY_MAX_CHARS = 20000

AskAgain = Callable[[str], Awaitable[tuple[int, str]]]


def strip_fences(text: str) -> str:
    """Same fence stripping `_phase_plan` has always used."""
    return text.strip().lstrip("```json").lstrip("```").rstrip("```").strip()


def parse_plan_json(text: str) -> tuple[bool, object, Exception | None]:
    """(parsed?, value, error). A JSON ``null`` reply is parsed, not failed.

    Catches every Exception, as the old inline parse did: a reply nested deep
    enough to raise RecursionError must block the plan, not escape it.
    """
    try:
        return True, json.loads(strip_fences(text)), None
    except Exception as exc:
        return False, None, exc


def text_near_error(text: str, exc: Exception) -> str:
    """The parsed text either side of the error position, marked ``<<HERE>>``."""
    clean = strip_fences(text)
    pos = getattr(exc, "pos", None)
    if not isinstance(pos, int):
        return clean[: 2 * ERROR_WINDOW_CHARS]
    start = max(0, pos - ERROR_WINDOW_CHARS)
    return clean[start:pos] + "<<HERE>>" + clean[pos:pos + ERROR_WINDOW_CHARS]


def _log_parse_failure(label: str, text: str, exc: Exception) -> None:
    # %r keeps the excerpt on one log line; Railway splits a raw newline.
    _log.warning("RA-1026: plan JSON parse failed (%s): %s — near error: %r",
                 label, exc, text_near_error(text, exc))


def build_json_repair_prompt(bad_reply: str, exc: Exception) -> str:
    reply = bad_reply
    if len(reply) > REPAIR_REPLY_MAX_CHARS:
        reply = reply[:REPAIR_REPLY_MAX_CHARS] + "\n[... truncated ...]"
    return (
        "Your previous reply was meant to be one JSON object, but it does not parse.\n"
        f"Parser error: {exc}\n\n"
        "Return the SAME plan again as one valid JSON object: the same units, the same "
        "confidence and the same risk notes. Change only what is needed to make it valid.\n"
        "Rules: no prose and no markdown fences; escape every double quote inside a string "
        "as \\\"; write a line break inside a string as \\n; no trailing commas; no comments.\n\n"
        "--- PREVIOUS REPLY ---\n" + reply + "\n--- END PREVIOUS REPLY ---"
    )


async def _ask_for_repair(plan_text: str, exc: Exception, ask_again: AskAgain) -> str | None:
    try:
        rc, text = await ask_again(build_json_repair_prompt(plan_text, exc))
    except Exception as err:  # timeout or SDK failure; CancelledError still propagates
        _log.warning("RA-8729: planner JSON repair call failed: %s: %s", type(err).__name__, err)
        return None
    if rc != 0 or not (text or "").strip():
        _log.warning("RA-8729: planner JSON repair call returned rc=%s with %d chars",
                     rc, len((text or "").strip()))
        return None
    return text


async def parse_plan_with_repair(plan_text: str, ask_again: AskAgain) -> tuple[bool, object]:
    """Parse the planner reply; on failure re-ask once. Returns (parsed?, value)."""
    ok, data, exc = parse_plan_json(plan_text)
    if ok:
        return True, data
    _log_parse_failure("first reply", plan_text, exc)
    repaired = await _ask_for_repair(plan_text, exc, ask_again)
    if repaired is None:
        return False, None
    ok, data, exc = parse_plan_json(repaired)
    if ok:
        _log.info("RA-8729: planner JSON repaired by one re-ask")
        return True, data
    _log_parse_failure("repair reply", repaired, exc)
    return False, None
