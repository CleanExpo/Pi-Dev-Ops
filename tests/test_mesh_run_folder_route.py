"""tests/test_mesh_run_folder_route.py — POST /api/mesh/run/held files one ticket per held run (RA-8885).

The runner sends closed-set facts only; the server writes the words. Linear is stubbed.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

HDR = {"X-Pi-CEO-Secret": "test-secret"}
RUN = {"host": "unite-mac-mini", "run_id": "abcd1234", "linear_id": "RA-8082",
       "code": "git_metadata_missing", "held_s": 7300}


@pytest.fixture
def held(monkeypatch):
    mod = importlib.import_module("app.server.routes.mesh_run_alert")
    monkeypatch.setattr(mod._mesh.config, "INTERNAL_WEBHOOK_SECRET", "test-secret", raising=False)
    filed: list = []
    state = {"ticket": "RA-9999"}

    def upsert(title, body, *, owner, founder_only, log):
        filed.append((title, body, owner, founder_only))
        return state["ticket"]

    monkeypatch.setattr(mod.red_signals, "upsert_red_linear_ticket", upsert)
    app = FastAPI()
    app.include_router(mod.router)
    return TestClient(app), filed, state


def test_it_files_one_ticket_named_for_the_host_and_run(held):
    client, filed, _ = held
    reply = client.post("/api/mesh/run/held", json=RUN, headers=HDR)
    assert reply.status_code == 200 and reply.json() == {"ticket": "RA-9999"}
    ((title, body, _owner, founder_only),) = filed
    assert title == "[RED] mesh runner: held run abcd1234 on unite-mac-mini"
    assert "RA-8082" in body and "git" in body.lower() and founder_only is False


def test_it_needs_the_machine_secret(held):
    client, filed, _ = held
    assert client.post("/api/mesh/run/held", json=RUN).status_code == 401
    assert client.post("/api/mesh/run/held", json=RUN, headers={"X-Pi-CEO-Secret": "no"}).status_code == 401
    assert filed == []


@pytest.mark.parametrize("bad", [{"code": "stage failed: /Users/x"}, {"run_id": "../../x"},
                                 {"host": "a b\nc"}, {"linear_id": "RA 1 [x](http://e)"},
                                 {"detail": "free text"}, {"held_s": -1}])
def test_it_takes_closed_facts_only(held, bad):
    client, filed, _ = held
    assert client.post("/api/mesh/run/held", json={**RUN, **bad}, headers=HDR).status_code == 422
    assert filed == []


def test_a_ticket_that_was_not_filed_is_an_error_the_runner_retries(held):
    client, _filed, state = held
    state["ticket"] = None
    assert client.post("/api/mesh/run/held", json=RUN, headers=HDR).status_code == 502


def test_the_app_serves_the_route():
    from app.server.main import app
    assert "/api/mesh/run/held" in {getattr(r, "path", "") for r in app.routes}


def test_every_code_the_runner_can_send_is_one_the_server_accepts():
    sys.path.insert(0, str(REPO_ROOT / "mesh"))
    import run_alert
    from app.server.routes import mesh_run_alert

    assert set(run_alert.CODES) == set(mesh_run_alert.MEANING)
