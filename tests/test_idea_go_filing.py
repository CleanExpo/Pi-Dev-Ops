"""RA-9121 — exactly one Linear job per GO: lost replies, crashes and earlier filings."""
from __future__ import annotations


import pytest
from idea_go_fakes import IDEA, PDO, UG, FakeLinear, _legacy, _promoted  # noqa: F401

from app.server.idea_pipeline import (
    PipelineGateError,
    append_and_examine,
    authorize_go_for,
    daily_snapshot,
    dispose_idea,
    try_execute_idea,
)
from app.server.idea_pipeline.store import default_store_dir, read_packet, write_packet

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


# ── Ideas approved under the old code: hand check only (Phill's ruling, 14/12/2026)

def _calls(log):
    def gql(query, variables=None):
        log.append(query)
        raise AssertionError("an old-code idea must not reach Linear")
    return gql


@pytest.mark.parametrize("fields", [
    {},
    {"execution_requested": True, "linear_ticket_error": "create_failed"},
    {"linear_ticket": {"identifier": "RA-7000", "id": "x", "url": "u", "state": "s"}},
])
def test_an_old_code_approval_is_never_bound_filed_or_linked(tmp_path, fields):
    idea = _legacy(tmp_path, **fields)
    with pytest.raises(PipelineGateError, match="check Linear by hand"):
        authorize_go_for(tmp_path, idea, "unite-group")
    log: list = []
    with pytest.raises(PipelineGateError, match="check Linear by hand"):
        try_execute_idea(tmp_path, idea, gql=_calls(log))
    assert log == []
    row = {r["idea_id"]: r for r in daily_snapshot(tmp_path)["unfiled"]}[idea]
    assert row["legacy_blocked"] is True
    assert row["legacy_ticket"] == (fields.get("linear_ticket") or {}).get("identifier")


def test_an_old_code_ticket_is_named_never_vouched_for(tmp_path):
    idea = _legacy(tmp_path, linear_ticket={"identifier": "RA-7000", "id": None, "url": None, "state": None})
    with pytest.raises(PipelineGateError, match="RA-7000"):
        try_execute_idea(tmp_path, idea, gql=_calls([]))


def test_a_new_go_never_searches_ticket_text(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    seen: list = []
    linear = FakeLinear()

    def spy(query, variables=None):
        seen.append(query)
        return linear(query, variables)

    try_execute_idea(tmp_path, idea, gql=spy)
    assert not any("description" in q for q in seen) and len(linear.creates) == 1


def test_a_create_reply_with_another_id_confirms_nothing(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError, match="unconfirmed"):
        try_execute_idea(tmp_path, idea, gql=FakeLinear(create="other_id"))
    assert not read_packet(default_store_dir(tmp_path), idea).get("linear_ticket")


def test_a_found_issue_without_an_identifier_confirms_nothing(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError, match="unconfirmed"):
        try_execute_idea(tmp_path, idea, gql=FakeLinear(lookup="found_no_identifier"))
    assert not read_packet(default_store_dir(tmp_path), idea).get("linear_ticket")


def test_park_after_an_old_filing_attempt_is_refused_so_nothing_can_hide_it(tmp_path):
    idea = _legacy(tmp_path, execution_requested=True, linear_ticket_error="create_failed")
    with pytest.raises(PipelineGateError, match="already on record"):
        dispose_idea(tmp_path, idea, "PARK")
    assert append_and_examine(tmp_path, IDEA)["go_at"]


def test_a_job_linked_by_its_reserved_id_reports_the_state_linear_holds(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(lookup="found", state="In Progress")
    filed = try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == [] and filed["linear_ticket"]["state"] == "In Progress"


def test_a_linear_refusal_is_not_reported_as_unreachable(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError) as exc:
        try_execute_idea(tmp_path, idea, gql=FakeLinear(create="rejected"))
    assert "refused" in str(exc.value) and "could not be reached" not in str(exc.value)


def test_a_success_reply_without_the_job_keeps_the_idea_recoverable(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError, match="unconfirmed"):
        try_execute_idea(tmp_path, idea, gql=FakeLinear(create="empty"))
    packet = read_packet(default_store_dir(tmp_path), idea)
    assert not packet.get("linear_ticket") and packet["linear_issue_uuid"]
    assert idea in {r["idea_id"] for r in daily_snapshot(tmp_path)["unfiled"]}


def test_a_crash_during_create_leaves_the_idea_unconfirmed_not_waiting(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(RuntimeError):
        try_execute_idea(tmp_path, idea, gql=FakeLinear(create="crash"))
    stored = read_packet(default_store_dir(tmp_path), idea)
    assert stored["linear_issue_uuid"] and stored["filing"]["state"] == "unconfirmed"


def test_linear_not_configured_is_named_not_called_unconfirmed(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    with pytest.raises(PipelineGateError, match="not configured"):
        try_execute_idea(tmp_path, idea, gql=lambda *_a, **_k: {"error": "no_api_key"})


def test_execute_without_a_bound_project_files_nothing(tmp_path):
    idea = _legacy(tmp_path)
    linear = FakeLinear()
    with pytest.raises(PipelineGateError, match="by hand"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []




def test_execute_note_names_no_destination_for_an_unbound_legacy_ticket():
    from app.server.routes.idea_pipeline import _execute_note

    assert "chosen project" in _execute_note({"project": {"id": "unite-group"}})
    legacy = _execute_note({"linear_ticket": {"identifier": "RA-1"}})
    assert "chosen project" not in legacy and "check Linear" in legacy


# ── Every writer and queue obeys the old-code rule (round 4) ─────────────────

_PARKED = {"go_at": None, "execution_requested": True, "linear_ticket_error": "create_failed"}


def test_re_entering_a_parked_old_code_idea_keeps_its_hand_check(tmp_path):
    idea = _legacy(tmp_path, **_PARKED)
    assert append_and_examine(tmp_path, IDEA)["linear_ticket_error"] == "create_failed"
    rows = {row["idea_id"]: row for row in daily_snapshot(tmp_path)["unfiled"]}
    assert rows[idea]["legacy_blocked"] is True
    with pytest.raises(PipelineGateError, match="by hand"):
        authorize_go_for(tmp_path, idea, "unite-group")


@pytest.mark.parametrize("fields", [{}, _PARKED])
def test_a_plan_ticket_is_never_attached_to_an_old_code_idea(tmp_path, fields):
    from app.server.idea_pipeline.mesh_packet import attach_plan_packet

    idea = _legacy(tmp_path, **fields)
    card = attach_plan_packet(tmp_path, "RA-555", "plan", title=IDEA)
    assert card["idea_id"] != idea
    assert not read_packet(default_store_dir(tmp_path), idea).get("linear_id")


def test_an_old_code_idea_never_takes_the_go_slot(tmp_path):
    _legacy(tmp_path, **_PARKED)
    current = daily_snapshot(tmp_path)["packet"]
    assert current is None or not current.get("linear_ticket_error")


@pytest.mark.parametrize("mode", ["other_node", "node_without_id"])
def test_a_lookup_listing_another_issue_is_a_failed_lookup(tmp_path, mode):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(lookup=mode)
    with pytest.raises(PipelineGateError, match="unconfirmed"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []
