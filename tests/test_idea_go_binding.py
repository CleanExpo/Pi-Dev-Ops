"""RA-9121 — GO binds the project Phill chose and files exactly one build job.

Before: GO carried no project, execute filed into IDEA_GO_PROJECT (default
pi-dev-ops), re-intake wiped a GO'd packet, two GOs could race, and a lost Linear
response could lead to a second job. No live Linear call: every request is faked.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest
from idea_go_fakes import IDEA, PDO, UG, FakeLinear, _filed_before, _legacy, _promoted  # noqa: F401

from app.server.idea_pipeline import (
    PipelineGateError,
    append_and_examine,
    authorize_go_for,
    daily_snapshot,
    dispose_idea,
    try_execute_idea,
)
from app.server.idea_pipeline.store import default_store_dir, read_packet

# ── GO needs a real, allowed project ─────────────────────────────────────────

def test_go_without_a_project_is_refused(tmp_path):
    idea = _promoted(tmp_path)
    with pytest.raises(PipelineGateError, match="project"):
        authorize_go_for(tmp_path, idea, "")
    assert read_packet(default_store_dir(tmp_path), idea)["go_at"] is None


@pytest.mark.parametrize("bad", ["no-such-project", "ccw-crm", "oh-my-codex"])
def test_go_refuses_unknown_hands_off_or_unregistered_projects(tmp_path, bad):
    idea = _promoted(tmp_path)
    with pytest.raises(PipelineGateError):
        authorize_go_for(tmp_path, idea, bad)


def test_ticket_is_filed_in_the_chosen_project_not_pi_dev_ops(tmp_path, monkeypatch):
    monkeypatch.delenv("IDEA_GO_PROJECT", raising=False)
    idea = _promoted(tmp_path)
    bound = authorize_go_for(tmp_path, idea, "unite-group")
    assert bound["project"]["id"] == "unite-group" and bound["project"]["repo"] == UG["repo"]
    linear = FakeLinear()
    done = try_execute_idea(tmp_path, idea, gql=linear)
    assert len(linear.creates) == 1
    assert linear.creates[0]["teamId"] == UG["linear_team_id"]
    assert linear.creates[0]["projectId"] == UG["linear_project_id"]
    assert done["linear_ticket"]["identifier"] == "RA-9001"
    assert done["filing"]["state"] == "filed"


def test_env_project_no_longer_decides_the_target(tmp_path, monkeypatch):
    monkeypatch.setenv("IDEA_GO_PROJECT", "pi-dev-ops")
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear()
    try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates[0]["projectId"] == UG["linear_project_id"] != PDO["linear_project_id"]


# ── Binding is one-way and survives re-analysis ──────────────────────────────

def test_rebinding_to_another_project_is_refused_and_same_project_is_a_no_op(tmp_path):
    idea = _promoted(tmp_path)
    first = authorize_go_for(tmp_path, idea, "unite-group")
    again = authorize_go_for(tmp_path, idea, "unite-group")
    assert again["go_at"] == first["go_at"]
    with pytest.raises(PipelineGateError, match="already"):
        authorize_go_for(tmp_path, idea, "pi-dev-ops")
    assert read_packet(default_store_dir(tmp_path), idea)["project"]["id"] == "unite-group"


def test_re_entering_a_gone_idea_keeps_its_approval_and_binding(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    again = append_and_examine(tmp_path, IDEA)
    assert again["idea_id"] == idea
    stored = read_packet(default_store_dir(tmp_path), idea)
    assert stored["verdict"] == "PROMOTE" and stored["go_at"] and stored["project"]["id"] == "unite-group"
    linear = FakeLinear()
    assert try_execute_idea(tmp_path, idea, gql=linear)["linear_ticket"]["identifier"] == "RA-9001"


def test_two_concurrent_gos_with_different_projects_bind_once(tmp_path):
    idea = _promoted(tmp_path)
    results: list = []
    barrier = threading.Barrier(2)

    def go(project):
        barrier.wait()
        try:
            results.append(authorize_go_for(tmp_path, idea, project)["project"]["id"])
        except PipelineGateError:
            results.append("refused")

    threads = [threading.Thread(target=go, args=(p,)) for p in ("unite-group", "pi-dev-ops")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results).count("refused") == 1
    assert read_packet(default_store_dir(tmp_path), idea)["project"]["id"] in results


def test_dispose_is_refused_once_a_linear_id_is_reserved(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError):
        try_execute_idea(tmp_path, idea, gql=FakeLinear(lookup="error"))
    with pytest.raises(PipelineGateError, match="Linear"):
        dispose_idea(tmp_path, idea, "KILL")


def test_a_go_on_record_cannot_be_re_decided_by_a_stale_screen(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError, match="already on record"):
        dispose_idea(tmp_path, idea, "PARK")
    kept = read_packet(default_store_dir(tmp_path), idea)
    assert kept["go_at"] and kept["project"]["id"] == "unite-group" and kept["verdict"] == "PROMOTE"


# ── Recovery comes from the packet store ─────────────────────────────────────

def test_unfiled_go_is_listed_from_the_store_even_when_intake_reparses_differently(tmp_path):
    packet = append_and_examine(tmp_path, "phill: Add a project selector to the idea panel")
    dispose_idea(tmp_path, packet["idea_id"], "PROMOTE")
    authorize_go_for(tmp_path, packet["idea_id"], "unite-group")
    with pytest.raises(PipelineGateError):
        try_execute_idea(tmp_path, packet["idea_id"], gql=FakeLinear(lookup="error"))
    snap = daily_snapshot(tmp_path)
    unfiled = {row["idea_id"]: row for row in snap["unfiled"]}
    assert packet["idea_id"] in unfiled
    assert unfiled[packet["idea_id"]]["filing"]["state"] == "unconfirmed"
    assert unfiled[packet["idea_id"]]["project"]["id"] == "unite-group"


def test_snapshot_lists_only_allowed_projects(tmp_path):
    ids = {row["id"] for row in daily_snapshot(tmp_path)["projects"]}
    assert "unite-group" in ids and "pi-dev-ops" in ids
    assert "ccw-crm" not in ids and "oh-my-codex" not in ids


def test_no_packet_write_happens_outside_the_store_lock():
    pkg = Path(__file__).resolve().parents[1] / "app" / "server" / "idea_pipeline"
    offenders = [p.name for p in pkg.glob("*.py")
                 if p.name != "store.py" and "write_packet(" in p.read_text(encoding="utf-8")]
    assert offenders == [], f"write through store.locked_update, not write_packet: {offenders}"
