"""RA-7593: every product ticket stopped at "planner confidence 35% ... 70% floor".

Confidence is the model's own number, read straight from its JSON (no
scoring). The positive controls below prove that reading can clear the floor.
The defect was the input: `_phase_plan` sent `spec[:3000]`, and on the
default "detailed" tier the ticket text starts after character 4,000 (the
workflow template, skills, lessons and past episodes come first). The planner
never saw the ticket it was asked to plan.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.server import session_phases
from app.server.autonomy import _build_brief
from app.server.brief import build_structured_brief
from app.server.planner_admission import (
    PLANNER_BRIEF_MAX_CHARS,
    PRODUCT_PLAN_CONFIDENCE_FLOOR,
    plan_confidence_floor,
    planner_brief_sections,
)
from app.server.session_model import BuildSession

TICKET = {
    "priority": 3,
    "title": "Storm report rows: print event times in the property's time zone",
    "description": (
        "`lib/reports/storm-assessment-rows.ts:79` formats storm event times in "
        "Australia/Sydney for every property. Use the property's time zone. "
        "Add a Queensland daylight-saving test.\n"
        "Second fix: move sections 6D and 6E after 6C in "
        "`lib/generate-iicrc-report-pdf.ts:837` and assert heading order."
    ),
    "identifier": "RA-8623",
    "url": "https://linear.app/unite-group/issue/RA-8623",
}
LAST_TICKET_LINE = "assert heading order"


def _plan(confidence: float) -> str:
    return json.dumps({
        "confidence": confidence,
        "risk_notes": "none",
        "units": [
            {"id": 1, "title": "Zone-aware times", "files": ["lib/reports/storm-assessment-rows.ts"]},
            {"id": 2, "title": "Section order", "files": ["lib/generate-iicrc-report-pdf.ts"]},
            {"id": 3, "title": "Tests", "files": ["tests/storm-rows.test.ts"]},
        ],
    })


def _product_spec() -> str:
    """The spec `run_build` hands to `_phase_plan` for an autonomy ticket."""
    spec = build_structured_brief(
        _build_brief(TICKET), "feature", "https://github.com/CleanExpo/RestoreAssist", "",
        complexity_tier="detailed",
        repo_context={
            "primary_language": "typescript", "test_framework": "vitest",
            "ci_commands": ["npm test"], "claude_md_summary": "c" * 400,
        },
    )
    episodes = "## Similar past episodes\n" + ("Earlier session notes. " * 80)
    return episodes + "\n\n" + spec


async def _run_plan(
    tmp_path, spec: str, sdk_result, **kwargs,
) -> tuple[bool, BuildSession, AsyncMock]:
    session = BuildSession(repo_url="https://example.test/repo", workspace=str(tmp_path))
    session.last_completed_phase = "sandbox"
    sdk = AsyncMock(return_value=sdk_result)
    with patch.object(session_phases, "_run_claude_via_sdk", new=sdk), \
         patch.object(session_phases, "em"), \
         patch.object(session_phases.persistence, "save_session"):
        accepted = await session_phases._phase_plan(session, spec, "", intent="feature", **kwargs)
    return accepted, session, sdk


def test_product_floor_is_still_70_percent() -> None:
    assert PRODUCT_PLAN_CONFIDENCE_FLOOR == 0.7
    for intent in ("feature", "bug", "refactor", ""):
        assert plan_confidence_floor(intent) == 0.7


@pytest.mark.asyncio
@pytest.mark.parametrize("confidence", [0.7, 0.85, 1.0])
async def test_positive_control_well_specified_plan_clears_the_floor(tmp_path, confidence) -> None:
    fenced = "```json\n" + _plan(confidence) + "\n```"
    accepted, session, _ = await _run_plan(tmp_path, _product_spec(), (0, fenced, 0.0))

    assert accepted is True, session.error
    assert session.last_completed_phase == "plan"
    assert f"**Confidence:** {confidence:.0%}" in session.plan


@pytest.mark.asyncio
async def test_planner_prompt_carries_the_whole_ticket_for_a_detailed_spec(tmp_path) -> None:
    spec = _product_spec()
    assert spec.find(LAST_TICKET_LINE) > 3000, "fixture must reproduce the production layout"

    _, _, sdk = await _run_plan(tmp_path, spec, (0, _plan(0.9), 0.0))
    prompt = sdk.call_args.args[0]

    assert TICKET["title"] in prompt
    assert LAST_TICKET_LINE in prompt
    assert "RA-8623" in prompt
    assert prompt.index(TICKET["title"]) < prompt.index("Build context")


@pytest.mark.asyncio
async def test_low_confidence_block_reason_shows_the_planners_risk_notes(tmp_path) -> None:
    plan = json.loads(_plan(0.35))
    plan["risk_notes"] = "Brief names no file for the PDF section order."
    accepted, session, _ = await _run_plan(tmp_path, _product_spec(), (0, json.dumps(plan), 0.0))

    assert accepted is False
    assert "below the required 70% floor" in session.error
    assert "Brief names no file" in session.error


def test_ticket_is_taken_after_the_last_start_marker() -> None:
    spec = (
        "--- USER BRIEF ---\nold episode brief\n--- END BRIEF ---\n"
        "header\n--- USER BRIEF ---\nthe real ticket\n--- END BRIEF ---\ngate"
    )
    brief, context = planner_brief_sections(spec)
    assert brief == "the real ticket"
    assert "header" in context and "gate" in context


@pytest.mark.asyncio
async def test_low_confidence_block_without_risk_notes_has_no_empty_suffix(tmp_path) -> None:
    plan = json.loads(_plan(0.35))
    plan["risk_notes"] = "   "
    accepted, session, _ = await _run_plan(tmp_path, _product_spec(), (0, json.dumps(plan), 0.0))

    assert accepted is False
    assert session.error.endswith("below the required 70% floor")


def test_start_marker_without_end_marker_is_treated_as_the_whole_ticket() -> None:
    spec = "header\n--- USER BRIEF ---\nticket text with no end marker"
    brief, context = planner_brief_sections(spec)
    assert brief == spec
    assert context == ""


def test_empty_spec_gives_an_empty_ticket() -> None:
    assert planner_brief_sections("") == ("", "")


def test_spec_without_markers_is_the_ticket() -> None:
    brief, context = planner_brief_sections("Implement the feature")
    assert brief == "Implement the feature"
    assert context == ""


def test_overlong_ticket_is_capped_and_says_so() -> None:
    long_text = "x" * (PLANNER_BRIEF_MAX_CHARS + 50)
    brief, _ = planner_brief_sections(f"--- USER BRIEF ---\n{long_text}\n--- END BRIEF ---")
    assert brief.endswith("[... truncated ...]")
    assert len(brief) < PLANNER_BRIEF_MAX_CHARS + 30


# A ticket may quote the brief markers itself (pasted logs, an earlier run).
# Parsing the markers back out of the spec then cuts the ticket in half, so
# `run_build` hands `_phase_plan` the raw ticket and the markers are not read.
QUOTING_TICKET = (
    "First task: fix the PDF section order.\n"
    "--- USER BRIEF ---\nquoted from an earlier run\n--- END BRIEF ---\n"
    "Second task: add the storm-row tests."
)


def test_ticket_quoting_the_markers_is_kept_whole_when_passed_raw() -> None:
    spec = build_structured_brief(QUOTING_TICKET, "feature", "", "", complexity_tier="basic")
    brief, context = planner_brief_sections(spec, ticket=QUOTING_TICKET)

    assert brief == QUOTING_TICKET
    assert "First task" not in context and "Second task" not in context
    assert "quoted from an earlier run" not in context


def test_raw_ticket_wins_when_the_spec_no_longer_carries_it() -> None:
    brief, context = planner_brief_sections("a rewritten plan-discovery spec", ticket="the ticket")
    assert brief == "the ticket"
    assert context == "a rewritten plan-discovery spec"


@pytest.mark.asyncio
async def test_planner_sees_both_halves_of_a_ticket_that_quotes_the_markers(tmp_path) -> None:
    spec = build_structured_brief(QUOTING_TICKET, "feature", "", "", complexity_tier="detailed")
    _, _, sdk = await _run_plan(tmp_path, spec, (0, _plan(0.9), 0.0), ticket=QUOTING_TICKET)
    prompt = sdk.call_args.args[0]
    ticket_section = prompt[:prompt.index("Build context")]

    assert "First task" in ticket_section
    assert "Second task" in ticket_section


def test_run_build_hands_the_raw_ticket_to_the_planner() -> None:
    import inspect  # noqa: PLC0415

    source = inspect.getsource(session_phases.run_build)
    assert "_phase_plan(session, spec, resume_from, intent=resolved_intent, ticket=brief)" in source
