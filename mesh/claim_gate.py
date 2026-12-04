"""mesh/claim_gate.py — what happens to a claim before any lane sees it (UNI-3772).

Every claim passes here first, whatever its lane and on a dry run too. A claim that
names a hands-off repository ends here as `failed`: no agent, no worktree, no plan
packet. A claim can reach a runner without passing a server path (one already held,
or handed over directly), so the runner asks the same owner itself.

The plan lane is dispatched from here too, so nothing reaches it unchecked. As in
plan_lane.py, the runner's globals arrive as `rt` rather than by import.
"""
from __future__ import annotations

from typing import Any, Optional

from repo_guard import claim_names_hands_off, hands_off


def before_build(claim: dict, rt: Any, dry_run: bool) -> Optional[dict]:
    """The plan of a claim that ends before the build lane, or None for the build lane."""
    if claim_names_hands_off(claim):
        plan = {"linear_id": claim["linear_id"], "claim_id": claim.get("id"), "agent": rt.AGENT_CMD}
        if dry_run:
            return {**plan, "dry_run": True, "error": hands_off.REFUSAL}
        return rt._fail_claim(plan, plan["linear_id"], "", hands_off.REFUSAL)
    if rt.plan_lane.lane_of(claim) == "plan" and not dry_run:
        return rt.plan_lane.run_plan_claim(claim, rt)
    return None
