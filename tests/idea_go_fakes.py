"""RA-9121 shared fakes for the idea GO tests. No live Linear call."""
from __future__ import annotations

import json
from pathlib import Path

from app.server.goal_ticket import _PROJECTS_JSON
from app.server.idea_pipeline import append_and_examine, dispose_idea
from app.server.idea_pipeline.store import default_store_dir, read_packet, write_packet

IDEA = "Teach shop owners to grow with a short video lesson each week."
_ROWS = {row["id"]: row for row in json.loads(_PROJECTS_JSON.read_text(encoding="utf-8"))["projects"]}
UG = _ROWS["unite-group"]
PDO = _ROWS["pi-dev-ops"]


class FakeLinear:
    """Linear double. ``lookup`` answers the reserved-id lookup: 'absent', 'found', 'error' or a callable."""

    def __init__(self, *, lookup="absent", create="ok", found_project=None, state="Ready for Pi-Dev"):
        self.lookup, self.create, self.found_project, self.state = lookup, create, found_project, state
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
            if self.create == "crash":
                raise RuntimeError("process died mid-request")
            if self.create == "lost":
                return {"error": "request_failed", "exception": "TimeoutError"}
            if self.create == "rejected":
                return {"errors": [{"message": "Argument Validation Error"}]}
            if self.create == "other_id":
                return {"data": {"issueCreate": {"success": True, "issue": {
                    "id": "someone-elses-id", "identifier": "RA-9002", "title": "x", "url": "u"}}}}
            if self.create == "empty":
                return {"data": {"issueCreate": {"success": True, "issue": None}}}
            return {"data": {"issueCreate": {"success": True, "issue": {
                "id": variables["input"].get("id"), "identifier": "RA-9001", "title": "x", "url": "u"}}}}
        if "eq: $id" in query:
            self.lookups.append(variables.get("id"))
            mode = self.lookup(self) if callable(self.lookup) else self.lookup
            if mode == "absent":
                return {"data": {"issues": {"nodes": []}}}
            if mode == "error":
                return {"error": "request_failed", "exception": "URLError"}
            if mode == "other_node":
                return {"data": {"issues": {"nodes": [{"id": "someone-elses-id", "identifier": "RA-9002"}]}}}
            if mode == "node_without_id":
                return {"data": {"issues": {"nodes": [{"identifier": "RA-9002"}]}}}
            if mode == "found_no_identifier":
                return {"data": {"issues": {"nodes": [{"id": variables.get("id"), "identifier": None}]}}}
            return {"data": {"issues": {"nodes": [{
                "id": variables.get("id"), "identifier": "RA-9001", "url": "u", "state": {"name": self.state},
                "project": {"id": self.found_project or UG["linear_project_id"]}}]}}}
        raise AssertionError(f"unexpected query: {query[:60]}")


def _promoted(root: Path) -> str:
    packet = append_and_examine(root, IDEA)
    dispose_idea(root, packet["idea_id"], "PROMOTE")
    return packet["idea_id"]


def _legacy(root: Path, **fields) -> str:
    """An old-code approval. ``go_at=None`` is the old GO, failed filing, then PARK."""
    idea = _promoted(root)
    store = default_store_dir(root)
    packet = read_packet(store, idea)
    packet.update({"go_at": "2026-12-01T00:00:00+00:00", **fields})
    write_packet(store, packet)
    return idea
