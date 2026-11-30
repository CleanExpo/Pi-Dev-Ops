"""Planner admission policy: JSON-only SDK call, visible failure reasons.

Pipeline Smoke session 49e62041 (Actions 34793463387, Railway deploy
f4fd797e) showed trust #750 succeeding, then the planner hanging until
``SDK generator timed out after 120s``. ``_run_claude_via_sdk`` maps that
to ``rc=1`` with empty text; ``_phase_plan`` then reports
``planner returned exit status 1`` and blocks generate.

The planner prompt is JSON-only. The generator SDK path is not: all tools,
adaptive thinking, no turn cap. Combined with the smoke brief's
"Full feature audit first" (classified detailed → 120 s budget) Claude
explores the clone until the timeout.

Official SDK docs: ``tools=[]`` disables built-in tools. ``allowed_tools=[]``
does not — that flag is permission pre-approval and an empty list is omitted.
"""

from __future__ import annotations

PLANNER_MAX_TURNS: int = 1
PLANNER_ROLE: str = "planner"
SMOKE_INTENT: str = "smoke"
PRODUCT_PLAN_CONFIDENCE_FLOOR: float = 0.7
SMOKE_PLAN_CONFIDENCE_FLOOR: float = 0.0


def is_smoke_intent(intent: str) -> bool:
    """True only for an explicit API ``intent=smoke``.

    ``classify_intent()`` never returns this value. Product plans cannot
    reach the smoke floor by keyword accident.
    """
    return (intent or "").strip().lower() == SMOKE_INTENT


def plan_confidence_floor(intent: str) -> float:
    """Planner confidence floor for this session intent.

    Product stays at 70% (RA-1026). Pipeline Smoke is a generate-admission
    canary, not a planner-calibration test.

    After #778 the planner is JSON-only (``tools=[]``, ``max_turns=1``).
    It cannot inspect ``scripts/send_telegram.py``. The smoke brief also
    says "Full feature audit first" (load-bearing for RA-1294 A3 duration)
    then "one-line comment". The planner prompt tells the model to lower
    confidence when assuming. Quiet-tip run 35528063288 (uptime=23319s,
    session 4a4a36165094) returned 55% and blocked generate. That number
    is the model following instructions, not a parse bug. RA-7593 owns
    the product-side 35-40% wall.
    """
    if is_smoke_intent(intent):
        return SMOKE_PLAN_CONFIDENCE_FLOOR
    return PRODUCT_PLAN_CONFIDENCE_FLOOR


def plan_below_confidence_floor(confidence: float, intent: str) -> str | None:
    """Block reason when confidence is under the intent's floor, else None."""
    floor = plan_confidence_floor(intent)
    if confidence < floor:
        return (
            f"planner confidence {confidence:.0%} is below the required "
            f"{floor:.0%} floor"
        )
    return None


def smoke_admitted_below_product_floor(confidence: float, intent: str) -> bool:
    """True when smoke admits a plan the product 70% floor would have blocked."""
    return (
        is_smoke_intent(intent)
        and confidence < PRODUCT_PLAN_CONFIDENCE_FLOOR
    )


def is_planner_phase(phase: str) -> bool:
    """True when the SDK ``phase`` role is the RA-1026 planner."""
    return (phase or "").split(".")[0] == PLANNER_ROLE


def plan_timeouts(tier: str) -> tuple[int, int]:
    """Return ``(sdk_timeout_s, wait_timeout_s)`` for the plan phase.

    detailed/advanced keep the longer window from RA-1178. The planner is
    now JSON-only, so both budgets should finish well inside this.
    """
    if (tier or "").lower() in ("detailed", "advanced"):
        return 120, 130
    return 60, 70


def planner_thinking_mode(phase: str, thinking: str, *, is_fable: bool) -> str:
    """Disable extended thinking for planner. Fable still requires adaptive."""
    if is_fable:
        return thinking
    if is_planner_phase(phase):
        return "disabled"
    return thinking


def planner_agent_option_overrides() -> dict[str, object]:
    """ClaudeAgentOptions kwargs that make the planner a single JSON turn.

    ``tools=[]`` is the documented "no built-in tools" switch
    (code.claude.com/docs/en/agent-sdk/python). ``setting_sources=[]``
    stops project ``permissions.allow`` from re-injecting Bash.
    """
    return {
        "tools": [],
        "max_turns": PLANNER_MAX_TURNS,
        "setting_sources": [],
    }


def apply_planner_agent_options(opts: dict, phase: str) -> dict:
    """Merge planner restrictions into SDK option kwargs. Other phases unchanged."""
    if is_planner_phase(phase):
        opts.update(planner_agent_option_overrides())
    return opts


def compose_agent_options(
    *,
    workspace: str,
    model: str,
    thinking_cfg: object,
    effort: object,
    betas: list,
    gate_on: bool,
    phase: str,
    can_use_tool: object = None,
) -> dict:
    """Build ClaudeAgentOptions kwargs. Planner is JSON-only (no tools).

    Generator keeps every built-in tool (RA-1172 bypassPermissions). Planner
    must not: tools + adaptive thinking is what burned 120 s then rc=1 on
    session 49e62041 (RA-7546).
    """
    opts: dict = {
        "cwd": workspace,
        "model": model,
        "thinking": thinking_cfg,
        "effort": effort,
        "betas": betas,
        "permission_mode": "default" if gate_on else "bypassPermissions",
        "can_use_tool": can_use_tool if gate_on else None,
    }
    if gate_on:
        opts["setting_sources"] = []
    return apply_planner_agent_options(opts, phase)


def instantiate_agent_options(option_cls: type, opts: dict):
    """Drop kwargs the installed SDK dataclass does not accept (e.g. ``tools``)."""
    from dataclasses import fields, is_dataclass  # noqa: PLC0415

    if is_dataclass(option_cls):
        valid = {item.name for item in fields(option_cls)}
        opts = {key: value for key, value in opts.items() if key in valid}
    return option_cls(**opts)


# RA-7593: `_phase_plan` used to send `spec[:3000]`. `build_structured_brief`
# puts the workflow template, skills, lessons and intent files BEFORE the
# ticket, and past episodes are prepended in front of that. On the default
# "detailed" tier the ticket started at character 4,000-5,500, so the planner
# never saw it, guessed, and reported 35-40% confidence. The ticket now goes
# first and whole; the rest of the spec follows, bounded.
BRIEF_START_MARKER = "--- USER BRIEF ---"
BRIEF_END_MARKER = "--- END BRIEF ---"
PLANNER_BRIEF_MAX_CHARS = 8000
PLANNER_CONTEXT_MAX_CHARS = 2500
_TRUNCATED = "\n[... truncated ...]"


def _cap(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + _TRUNCATED


def _ticket_from_markers(spec: str) -> tuple[str, str]:
    """Fallback when the raw ticket is not supplied: read the brief markers.

    The ticket is the text between the LAST start marker and the end marker
    after it: past episodes are prepended to the spec and may quote older
    briefs. A spec without the markers is the ticket itself, no context.
    """
    start = spec.rfind(BRIEF_START_MARKER)
    end = spec.find(BRIEF_END_MARKER, start + 1) if start >= 0 else -1
    if start < 0 or end < 0:
        return spec, ""
    return spec[start + len(BRIEF_START_MARKER):end], (
        spec[:start] + spec[end + len(BRIEF_END_MARKER):]
    )


def planner_brief_sections(spec: str, ticket: str | None = None) -> tuple[str, str]:
    """Return ``(ticket_brief, build_context)`` for the planner prompt.

    Pass the raw ``ticket`` whenever the caller has it: a ticket may quote the
    brief markers itself, and parsing them back out would cut it in half. Its
    ``build_structured_brief`` block is then removed from the context verbatim.
    """
    spec = spec or ""
    if ticket is None:
        brief, context = _ticket_from_markers(spec)
    else:
        block = f"{BRIEF_START_MARKER}\n{ticket}\n{BRIEF_END_MARKER}"
        head, found, tail = spec.rpartition(block)
        brief, context = ticket, (head + tail) if found else spec
    return _cap(brief, PLANNER_BRIEF_MAX_CHARS), _cap(context, PLANNER_CONTEXT_MAX_CHARS)


_PLAN_OUTPUT_RULES = (
    "Output this JSON shape EXACTLY (no markdown fences):\n"
    "{\n"
    '  "units": [\n'
    "    {\n"
    '      "id": 1,\n'
    '      "title": "...",\n'
    '      "files": ["path/to/file.py"],\n'
    '      "test_scenarios": ["happy path: ...", "edge case: ..."],\n'
    '      "is_behavioral": true\n'
    "    }\n"
    "  ],\n"
    '  "confidence": 0.0,\n'
    '  "risk_notes": "..."\n'
    "}\n\n"
    "Rules:\n"
    "- 3-8 units maximum.\n"
    "- Be specific about file paths: use paths the ticket names, otherwise "
    "the repo context.\n"
    "- For non-behavioral units (config, scaffolding, docs) set "
    "is_behavioral: false and omit test_scenarios.\n"
    "- confidence is 0.0-1.0 (your certainty this plan fully covers the brief).\n"
    "- If the brief is ambiguous, STILL produce a plan — make reasonable "
    "assumptions, record them in risk_notes, and lower confidence. DO NOT "
    "ask for clarification. DO NOT output any text outside the JSON object.\n"
    "- Your very first character MUST be `{` and your very last character "
    "MUST be `}`. Anything else is a hard failure."
)


def build_planning_prompt(
    spec: str, repo_context_snippet: str, ticket: str | None = None,
) -> str:
    """JSON-only planner prompt. The ticket is always first and complete."""
    brief, context = planner_brief_sections(spec, ticket)
    context_block = (
        f"Build context (workflow and conventions; may be truncated):\n{context}\n\n"
        if context else ""
    )
    return (
        "You are a planning agent. Your ONLY output is a JSON object — no prose, "
        "no questions, no markdown, no explanation.\n\n"
        f"Ticket brief (the work to plan):\n{brief}\n\n"
        f"{context_block}"
        f"Repo context: {repo_context_snippet or 'not available'}\n\n"
        f"{_PLAN_OUTPUT_RULES}"
    )


def sdk_failure_detail(rc: int, text: str) -> str:
    """Human-readable plan-block reason, including swallowed SDK errors."""
    extra = (text or "").strip()
    if rc != 0:
        if extra:
            return f"planner returned exit status {rc} ({extra})"
        return f"planner returned exit status {rc}"
    return "planner returned empty output"
