"""mesh_run_alert.py — one ticket for a mesh run that cannot settle (RA-8885).

POST /api/mesh/run/held   — from a runner (machines; shared secret)

A held run keeps its claim, folder and journal while the runner retries it. When that has
gone on too long, mesh/run_alert.py asks here for a ticket, once. The runner sends
closed-set facts only and this route writes the words, so no git output, path or free text
from a machine reaches Linear. A ticket that could not be filed answers 502 and the runner
asks again.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import red_signals
from . import mesh as _mesh

log = logging.getLogger("pi-ceo.routes.mesh_run_alert")
router = APIRouter(prefix="/api/mesh", tags=["mesh"])

# Keys must equal mesh/run_alert.py CODES (tests/test_mesh_run_folder_route.py).
MEANING = {
    "stale_index_lock": "A leftover git index.lock stops the work in the run folder being saved.",
    "git_metadata_missing": "The run folder has lost its git metadata, so git cannot read it.",
    "files_missing": "Tracked files are gone from a folder an older runner left; nothing was committed.",
    "work_not_kept": "The work in the run folder could not be saved to its branch.",
    "folder_not_removed": "The work is saved but the run folder will not go.",
    "outcome_unknown": "The run's ending began but its result was never written down.",
    "journal_unreadable": "The run's journal file cannot be read or is incomplete.",
    "settle_lock_held": "The run's settlement lock is never free (on Windows it never is).",
    "run_not_proven_dead": "The runner cannot prove the run or its agent has stopped.",
    "server_refused_release": "The server keeps refusing the run's final update.",
    "reconcile_failed": "Settling the run raised an error.",
    "repo_hands_off": "The run's repository is hands-off, or its origin cannot be read, so nothing in it is touched.",
}


class HeldRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    run_id: str = Field(pattern=r"^[0-9a-f]{8}$")
    linear_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    code: str
    held_s: int = Field(ge=0)

    @field_validator("code")
    @classmethod
    def known(cls, value: str) -> str:
        if value not in MEANING:
            raise ValueError("unknown code")
        return value


def _ticket(run: HeldRun) -> tuple[str, str]:
    title = f"[RED] mesh runner: held run {run.run_id} on {run.host}"
    body = (
        f"A mesh run on `{run.host}` has been held for {run.held_s // 60} minutes and cannot settle.\n\n"
        f"- Ticket the run was working: {run.linear_id}\n"
        f"- Run: `{run.run_id}`\n"
        f"- Reason (`{run.code}`): {MEANING[run.code]}\n\n"
        f"Nothing has been discarded: the run keeps its claim, folder and journal. On that machine, "
        f"read `mesh-runs/{run.run_id}.json` in the runner's state folder and the runner log. "
        f"The runner raises this run once; close this ticket when the journal is gone."
    )
    return title, body


@router.post("/run/held")
def run_held(run: HeldRun, x_pi_ceo_secret: Optional[str] = Header(None)) -> dict:
    _mesh._check_secret(x_pi_ceo_secret)
    title, body = _ticket(run)
    ticket = red_signals.upsert_red_linear_ticket(title, body, owner="Senior PM",
                                                  founder_only=False, log=log)
    if not ticket:
        raise HTTPException(502, "the ticket was not filed")
    return {"ticket": ticket}
