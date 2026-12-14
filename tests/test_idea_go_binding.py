"""RA-9121 — GO binds the project Phill chose and files exactly one build job.

Before: GO carried no project, execute filed into IDEA_GO_PROJECT (default
pi-dev-ops), re-intake wiped a GO'd packet, two GOs could race, and a lost Linear
response could lead to a second job. No live Linear call: every request is faked.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from app.server.goal_ticket import _PROJECTS_JSON
from app.server.idea_pipeline import (
    PipelineGateError,
    append_and_examine,
    authorize_go_for,
    daily_snapshot,
    dispose_idea,
    try_execute_idea,
)
from app.server.idea_pipeline.store import default_store_dir, read_packet, write_packet

IDEA = "Teach shop owners to grow with a short video lesson each week."
_ROWS = {row["id"]: row for row in json.loads(_PROJECTS_JSON.read_text(encoding="utf-8"))["projects"]}
UG = _ROWS["unite-group"]
PDO = _ROWS["pi-dev-ops"]


class FakeLinear:
    """Linear double. ``lookup`` answers ``issue(id:)``: 'absent', 'found', 'error' or a callable."""

    def __init__(self, *, lookup="absent", create="ok", found_project=None):
        self.lookup, self.create, self.found_project = lookup, create, found_project
        self.creates: list[dict] = []
        self.lookups: list[str] = []

    def __call__(self, query, variables=None):
        variables = variables or {}
        if "team(id" in query:
            return {"data": {"team": {
                "states": {"nodes": [{"id": "st-ready", "name": "Ready for Pi-Dev"}]},
                "labels": {"nodes": [{"id": "lb-auto", "name": "pi-dev:autonomous"}]}}}}
        if "issueCreate" in query:
            self.creates.append(variables["input"])
            if self.create == "lost":
                return {"error": "request_failed", "exception": "TimeoutError"}
            return {"data": {"issueCreate": {"success": True, "issue": {
                "id": variables["input"].get("id"), "identifier": "RA-9001", "title": "x", "url": "u"}}}}
        if "issue(id" in query:
            self.lookups.append(variables.get("id"))
            mode = self.lookup(self) if callable(self.lookup) else self.lookup
            if mode == "absent":
                return {"errors": [{"message": "Entity not found: Issue"}]}
            if mode == "error":
                return {"error": "request_failed", "exception": "URLError"}
            return {"data": {"issue": {"id": variables.get("id"), "identifier": "RA-9001", "url": "u",
                                       "project": {"id": self.found_project or UG["linear_project_id"]}}}}
        if "issues(" in query:
            return {"data": {"issues": {"nodes": []}}}
        raise AssertionError(f"unexpected query: {query[:60]}")


def _promoted(root: Path) -> str:
    packet = append_and_examine(root, IDEA)
    dispose_idea(root, packet["idea_id"], "PROMOTE")
    return packet["idea_id"]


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


def test_dispose_before_filing_clears_project_and_go_together(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    parked = dispose_idea(tmp_path, idea, "PARK")
    assert parked["go_at"] is None and parked.get("project") is None


# ── Exactly one job across lost responses ────────────────────────────────────

def test_two_executes_make_one_create(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear()
    try_execute_idea(tmp_path, idea, gql=linear)
    try_execute_idea(tmp_path, idea, gql=linear)
    assert len(linear.creates) == 1


def test_lost_create_retries_send_the_same_reserved_id(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(create="lost")
    for _ in range(2):
        with pytest.raises(PipelineGateError, match="unconfirmed"):
            try_execute_idea(tmp_path, idea, gql=linear)
    assert len(linear.creates) == 2
    assert linear.creates[0]["id"] and linear.creates[0]["id"] == linear.creates[1]["id"]
    stored = read_packet(default_store_dir(tmp_path), idea)
    assert stored["filing"]["state"] == "unconfirmed" and not stored.get("linear_ticket")


def test_a_committed_create_whose_reply_was_lost_is_linked_on_retry(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(create="lost", lookup=lambda fake: "found" if fake.creates else "absent")
    with pytest.raises(PipelineGateError):
        try_execute_idea(tmp_path, idea, gql=linear)
    linked = try_execute_idea(tmp_path, idea, gql=linear)
    assert len(linear.creates) == 1 and linked["linear_ticket"]["identifier"] == "RA-9001"
    assert linear.lookups[-1] == linear.creates[0]["id"]


def test_unanswerable_lookup_never_creates(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(lookup="error")
    with pytest.raises(PipelineGateError, match="unconfirmed"):
        try_execute_idea(tmp_path, idea, gql=linear)
    # The first attempt has no earlier create to find, so it may create; the lookup
    # before it fails, which must stop the create.
    assert linear.creates == []


def test_found_issue_in_another_project_is_refused(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    store = default_store_dir(tmp_path)
    packet = read_packet(store, idea)
    packet["linear_issue_uuid"] = "00000000-0000-4000-8000-000000000001"
    write_packet(store, packet)
    linear = FakeLinear(lookup="found", found_project=PDO["linear_project_id"])
    with pytest.raises(PipelineGateError, match="another project"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []


# ── Legacy packets are never filed twice ─────────────────────────────────────

def _legacy(root: Path, **fields) -> str:
    idea = _promoted(root)
    store = default_store_dir(root)
    packet = read_packet(store, idea)
    packet.update(go_at="2026-12-01T00:00:00+00:00", **fields)
    write_packet(store, packet)
    return idea


def test_legacy_packet_with_a_ticket_cannot_be_bound(tmp_path):
    idea = _legacy(tmp_path, linear_ticket={"identifier": "RA-7000", "id": "x", "url": "u", "state": "s"})
    with pytest.raises(PipelineGateError, match="RA-7000"):
        authorize_go_for(tmp_path, idea, "unite-group")


def test_legacy_packet_that_tried_to_file_is_not_auto_filed(tmp_path):
    idea = _legacy(tmp_path, execution_requested=True, linear_ticket_error="create_failed")
    with pytest.raises(PipelineGateError, match="Linear"):
        authorize_go_for(tmp_path, idea, "unite-group")


def test_legacy_go_that_never_tried_to_file_may_bind_once(tmp_path):
    idea = _legacy(tmp_path)
    bound = authorize_go_for(tmp_path, idea, "unite-group")
    assert bound["project"]["id"] == "unite-group" and bound["go_at"] == "2026-12-01T00:00:00+00:00"


def test_execute_without_a_bound_project_files_nothing(tmp_path):
    idea = _legacy(tmp_path)
    linear = FakeLinear()
    with pytest.raises(PipelineGateError, match="project"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []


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
