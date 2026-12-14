"""RA-9121 — exactly one Linear job per GO: lost replies, crashes and earlier filings."""
from __future__ import annotations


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


# ── Legacy packets are never filed twice ─────────────────────────────────────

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


def test_an_earlier_filing_in_another_project_is_refused_not_duplicated(tmp_path):
    idea = _legacy(tmp_path)  # the old code may have filed before it saved anything
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(prior=[_filed_before(idea, PDO["linear_project_id"])])
    with pytest.raises(PipelineGateError, match="RA-7000"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []
    assert not read_packet(default_store_dir(tmp_path), idea).get("linear_issue_uuid")


def _blocked(tmp_path, idea, linear):
    """Execute must refuse, name the issue, create nothing and keep the idea on screen."""
    with pytest.raises(PipelineGateError, match="RA-70"):
        try_execute_idea(tmp_path, idea, gql=linear)
    packet = read_packet(default_store_dir(tmp_path), idea)
    rows = {r["idea_id"]: r for r in daily_snapshot(tmp_path)["unfiled"]}
    assert linear.creates == [] and not packet.get("linear_ticket") and not packet.get("linear_issue_uuid")
    assert rows[idea]["legacy_blocked"] is True


def test_an_earlier_filing_found_by_text_blocks_and_is_never_linked(tmp_path):
    idea = _legacy(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    _blocked(tmp_path, idea, FakeLinear(prior=[_filed_before(idea, UG["linear_project_id"])]))


def test_text_added_below_the_footer_still_blocks_a_second_job(tmp_path):
    idea = _legacy(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    edited = _filed_before(idea, UG["linear_project_id"])
    edited["description"] += "\n\nNote from Phill: started on this."
    _blocked(tmp_path, idea, FakeLinear(prior=[edited]))


def test_a_footer_stored_with_escaped_backticks_still_blocks(tmp_path):
    idea = _legacy(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    escaped = _filed_before(idea, UG["linear_project_id"])
    escaped["description"] = escaped["description"].replace("`", "\\`")
    _blocked(tmp_path, idea, FakeLinear(prior=[escaped]))


def test_a_copied_footer_never_passes_as_the_build_job(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    note = _filed_before(idea, UG["linear_project_id"], ident="RA-7010")
    note["description"] = "Backlog note quoting the job.\n" + note["description"].split("---\n")[1]
    _blocked(tmp_path, idea, FakeLinear(prior=[note]))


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


def test_earlier_filing_search_that_fails_reserves_and_creates_nothing(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    linear = FakeLinear(search="error")
    with pytest.raises(PipelineGateError, match="unconfirmed"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []
    assert not read_packet(default_store_dir(tmp_path), idea).get("linear_issue_uuid")


def test_copied_idea_text_without_the_footer_is_not_an_earlier_filing(tmp_path):
    idea = _promoted(tmp_path)
    authorize_go_for(tmp_path, idea, "unite-group")
    copied = _filed_before(idea, PDO["linear_project_id"])
    copied["description"] = f"Someone pasted idea `{idea}` into a note."
    linear = FakeLinear(prior=[copied])
    assert try_execute_idea(tmp_path, idea, gql=linear)["linear_ticket"]["identifier"] == "RA-9001"
    assert len(linear.creates) == 1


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
    with pytest.raises(PipelineGateError, match="project"):
        try_execute_idea(tmp_path, idea, gql=linear)
    assert linear.creates == []




def test_execute_note_names_no_destination_for_an_unbound_legacy_ticket():
    from app.server.routes.idea_pipeline import _execute_note

    assert "chosen project" in _execute_note({"project": {"id": "unite-group"}})
    legacy = _execute_note({"linear_ticket": {"identifier": "RA-1"}})
    assert "chosen project" not in legacy and "check Linear" in legacy
