"""RA-8729: one malformed planner reply killed the whole build.

Production, 30/11/2026 02:47 UTC, session 9939520bcfa7: the first session to
reach planning after RA-7593 deployed was blocked with
``plan JSON parse failed: Expecting ',' delimiter: line 59 column 787``.
`_phase_plan` made one call and one `json.loads`; any parse error blocked the
build, and the log kept only the first 200 characters, so the bad character
was invisible.

The fix re-asks the planner ONCE with the parser error and its own reply.
A second bad reply, or a re-ask that fails, still blocks. The 0.7 floor is
unchanged: a repaired plan is judged exactly like a first-time plan.
"""

from __future__ import annotations

import asyncio
import json
import logging
from unittest.mock import AsyncMock, patch

import pytest

from app.server import session_phases
from app.server.session_model import BuildSession

BLOCK_REASON = "planner output is not valid JSON"


def _plan(confidence: float = 0.85, risk: str = "none") -> str:
    """Multi-line, risk notes last: the bad quote lands deep in the reply,
    as it did in production (line 59), past the old 200-character log cut."""
    return json.dumps({
        "confidence": confidence,
        "units": [
            {"id": 1, "title": "Inventory skills", "files": ["skills/"]},
            {"id": 2, "title": "Catalogue entries", "files": ["skills/index.md"]},
            {"id": 3, "title": "Tests", "files": ["tests/test_skills.py"]},
        ],
        "risk_notes": risk,
    }, indent=2)


def _unescaped_quote_plan() -> str:
    """The production shape: a raw double quote inside a string, deep in the reply."""
    good = _plan(risk="PLACEHOLDER")
    return good.replace("PLACEHOLDER", 'assumes the "skills" folder is canonical')


async def _run_plan(tmp_path, replies) -> tuple[bool, BuildSession, AsyncMock]:
    session = BuildSession(repo_url="https://example.test/repo", workspace=str(tmp_path))
    session.last_completed_phase = "sandbox"
    sdk = AsyncMock(side_effect=replies)
    with patch.object(session_phases, "_run_claude_via_sdk", new=sdk), \
         patch.object(session_phases, "em"), \
         patch.object(session_phases.persistence, "save_session"):
        accepted = await session_phases._phase_plan(
            session, "--- USER BRIEF ---\nInventory the skills.\n--- END BRIEF ---", "",
            intent="feature",
        )
    return accepted, session, sdk


def test_the_bad_reply_really_is_invalid_json() -> None:
    """Positive control: the fixture reproduces a parse failure."""
    with pytest.raises(json.JSONDecodeError):
        json.loads(_unescaped_quote_plan())


@pytest.mark.asyncio
async def test_valid_first_reply_makes_no_second_call(tmp_path) -> None:
    accepted, _, sdk = await _run_plan(tmp_path, [(0, _plan(), None)])
    assert accepted is True
    assert sdk.await_count == 1


@pytest.mark.asyncio
async def test_one_bad_reply_is_repaired_by_one_reask(tmp_path) -> None:
    accepted, session, sdk = await _run_plan(
        tmp_path, [(0, _unescaped_quote_plan(), None), (0, _plan(), None)],
    )
    assert accepted is True, session.error
    assert sdk.await_count == 2
    assert session.last_completed_phase == "plan"
    assert (tmp_path / ".pi-ceo" / session.id / "PLAN.md").is_file()


@pytest.mark.asyncio
async def test_reask_prompt_carries_the_error_and_the_bad_reply(tmp_path) -> None:
    bad = _unescaped_quote_plan()
    _, _, sdk = await _run_plan(tmp_path, [(0, bad, None), (0, _plan(), None)])
    prompt = sdk.await_args_list[1].args[0]
    assert "Expecting ',' delimiter" in prompt
    assert bad in prompt
    assert sdk.await_args_list[1].kwargs.get("phase") == "planner"


@pytest.mark.asyncio
async def test_two_bad_replies_still_block(tmp_path) -> None:
    bad = _unescaped_quote_plan()
    accepted, session, sdk = await _run_plan(tmp_path, [(0, bad, None), (0, bad, None)])
    assert accepted is False
    assert BLOCK_REASON in session.error
    assert sdk.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [(1, "", None), (0, "   ", None), (1, _plan(), None)])
async def test_failed_reask_still_blocks(tmp_path, second) -> None:
    accepted, session, sdk = await _run_plan(tmp_path, [(0, _unescaped_quote_plan(), None), second])
    assert accepted is False
    assert BLOCK_REASON in session.error
    assert sdk.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [asyncio.TimeoutError(), RuntimeError("sdk down")])
async def test_reask_that_raises_still_blocks(tmp_path, exc) -> None:
    accepted, session, sdk = await _run_plan(tmp_path, [(0, _unescaped_quote_plan(), None), exc])
    assert accepted is False
    assert BLOCK_REASON in session.error
    assert sdk.await_count == 2


@pytest.mark.asyncio
async def test_deeply_nested_reply_blocks_instead_of_raising(tmp_path) -> None:
    """json.loads raises RecursionError, not ValueError, on very deep nesting.
    The old inline parse caught Exception and blocked; so must the new one."""
    deep = "[" * 100_000 + "]" * 100_000
    accepted, session, sdk = await _run_plan(tmp_path, [(0, deep, None), (0, deep, None)])
    assert accepted is False
    assert BLOCK_REASON in session.error
    assert sdk.await_count == 2


@pytest.mark.asyncio
async def test_repaired_plan_below_the_floor_is_still_blocked(tmp_path) -> None:
    accepted, session, _ = await _run_plan(
        tmp_path, [(0, _unescaped_quote_plan(), None), (0, _plan(confidence=0.4), None)],
    )
    assert accepted is False
    assert "below the required 70% floor" in session.error


@pytest.mark.asyncio
async def test_parse_failure_log_shows_the_text_around_the_error_on_one_line(
    tmp_path, caplog,
) -> None:
    bad = _unescaped_quote_plan()
    with caplog.at_level(logging.WARNING):
        await _run_plan(tmp_path, [(0, bad, None), (0, bad, None)])
    failures = [r.getMessage() for r in caplog.records if "plan JSON parse failed" in r.getMessage()]
    assert failures, "no parse-failure log line"
    assert all("\n" not in line for line in failures)
    # The marker sits exactly at the parser's error position: the raw quote.
    assert any('assumes the "<<HERE>>skills" folder' in line for line in failures)
