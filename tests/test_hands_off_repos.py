"""UNI-3772: no executor may claim, build, clone or push a hands-off repository.

Founder rule of 13/11/2026: the repositories used here are hands-off for every
agent. The ticket used here is otherwise fully eligible, and every refusal has a
control that admits the same input for an ordinary repository.

Nothing here touches a real checkout or the network: every subprocess call that
would leave the process is faked. The mesh runner cases are in
``test_hands_off_runner.py``.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.server import (
    autonomy, autopr, burndown, config_loader, delivery_collect, git_auth, mesh_lanes, orchestration_run, session_phases,
)
from app.server.autonomy_eligibility import (
    claim_refusal, issue_is_claimable, registry_repos,
)
from app.server.session_model import BuildSession

REPO_ROOT = Path(__file__).resolve().parents[1]
CCW = "CleanExpo/CCW-CRM"
CONTROL = "CleanExpo/RestoreAssist"
DENIED_FORMS = [
    CCW, "CleanExpo/ccw-warehouse", f"https://github.com/{CCW}.git",
    f"https://github.com/{CCW}/", "git@github.com:CleanExpo/ccw-crm.git", "someone-else/CCW-CRM",
]
REFUSED = "hands-off-repo"
# Other spellings a clone or an API call still resolves to the same repository.
SPELLINGS = [
    "https://github.com/CleanExpo/{encoded}.git", "https://github.com/CleanExpo/{twice}",
    "https://github.com/CleanExpo%2F{plain}", "https://github.com/CleanExpo/{plain}/.git",
    "https://github.com/CleanExpo/{plain}/tree/main", "https://github.com/CleanExpo/{plain}?tab=readme",
    "https://github.com/CleanExpo/{plain}#readme", "https://api.github.com/repos/CleanExpo/{plain}/pulls",
    "https://github.com/CleanExpo/{plain}.wiki.git",
]
DENIED_NAMES = {"plain": "CCW-CRM", "encoded": "CCW%2DCRM", "twice": "CCW%252DCRM"}
CONTROL_NAMES = {"plain": "Pi-Dev-Ops", "encoded": "Pi%2DDev%2DOps", "twice": "Pi%252DDev%252DOps"}


def _project_id(repo: str) -> str:
    return next(pid for pid, name in registry_repos().items() if name.lower() == repo.lower())


def _ticket(repo: str = CCW, *, state: str = "Ready for Pi-Dev",
            labels: tuple[str, ...] = ("pi-dev:autonomous",), description: str = "") -> dict:
    return {
        "id": "uuid-1", "identifier": "UNI-1", "description": description,
        "state": {"name": state}, "labels": {"nodes": [{"name": n} for n in labels]},
        "project": {"id": _project_id(repo)},
    }


def _claimable(ticket: dict) -> bool:
    return issue_is_claimable(ticket, registered_project_ids=set(registry_repos()))


def test_poller_refuses_an_otherwise_eligible_ticket():
    assert _claimable(_ticket(CONTROL)) is True
    assert _claimable(_ticket(CCW)) is False
    assert claim_refusal(_ticket(CCW)) == REFUSED


@pytest.mark.parametrize("labels,description", [
    (("pi-dev:autonomous", f"repo:https://github.com/{CCW}"), ""),
    (("pi-dev:autonomous",), "Fix it.\nrepo: CleanExpo/ccw-warehouse\n"),
])
def test_poller_refuses_a_repo_override_from_another_project(labels, description):
    assert claim_refusal(_ticket(CONTROL, labels=labels, description=description)) == REFUSED
    allowed = _ticket(CONTROL, labels=("pi-dev:autonomous", "repo:CleanExpo/Synthex"))
    assert claim_refusal(allowed) is None


def test_claim_refusal_raises_when_the_registry_cannot_be_read(monkeypatch, tmp_path):
    ticket = _ticket(CONTROL)
    monkeypatch.setattr(config_loader, "PROJECTS_JSON", tmp_path / "absent.json")
    with pytest.raises(FileNotFoundError):
        claim_refusal(ticket)


@pytest.mark.parametrize("label", ["pi-dev:autonomous", "mesh:auto", "idea:plan"])
def test_mesh_claim_paths_refuse_every_lane(monkeypatch, label):
    monkeypatch.setattr("app.server.autonomy_queue.within_token_cap", lambda _id: True)
    repos = registry_repos()
    control = _ticket(CONTROL, state="Todo", labels=(label,))
    assert mesh_lanes.eligible(control, repos) is True
    refused = _ticket(CCW, state="Todo", labels=(label,))
    assert mesh_lanes.eligible(refused, repos) is False
    assert mesh_lanes.run_refusal(refused) == REFUSED


def test_poller_refuses_on_the_annotated_repo_alone():
    """The poller and burndown annotate `_repo_url`; it is read even with no project field."""
    ticket = _ticket(CONTROL, labels=("pi-dev:autonomous",))
    del ticket["project"]
    assert claim_refusal({**ticket, "_repo_url": f"https://github.com/{CCW}"}) == REFUSED
    assert claim_refusal({**ticket, "_repo_url": f"https://github.com/{CONTROL}"}) is None


@pytest.mark.parametrize("repo,dispatched", [(CONTROL, 1), (CCW, 0)])
def test_mesh_dispatcher_drops_a_named_hands_off_ticket(repo, dispatched):
    ticket = _ticket(repo, state="Todo", labels=("mesh:auto",))
    ticket["state"]["type"] = "unstarted"
    assert len(mesh_lanes.explicit(lambda _query: {"issue": ticket}, ["UNI-1"])) == dispatched


@pytest.mark.asyncio
async def test_push_phase_never_pushes_a_hands_off_session(monkeypatch):
    calls: list[tuple] = []

    async def fake_run_cmd(_cwd, *args, **_kwargs):
        calls.append(args)
        return (0, "abc1234 change", "") if args[:2] == ("git", "log") else (1, "", "fake")

    async def allow(*_a, **_k):
        return True

    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(session_phases, "run_cmd", fake_run_cmd)
    monkeypatch.setattr(session_phases, "_release_gate", allow)
    monkeypatch.setattr(session_phases.board_review, "allows_push", allow)
    monkeypatch.setattr(session_phases, "em", lambda *_a, **_k: None)
    _files, pushed = await session_phases._phase_push(BuildSession(repo_url=f"https://github.com/{CCW}"), 7)
    assert pushed is False
    assert [c for c in calls if "push" in c] == []


def test_weekly_enhancement_loop_leaves_hands_off_repos_out():
    spec = importlib.util.spec_from_file_location(
        "weekly_hands_off", REPO_ROOT / "scripts" / "weekly_enhancement_loop.py")
    weekly = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(weekly)
    repos = weekly.load_repos()
    assert CONTROL in repos and CCW not in repos
    with pytest.raises(ValueError):
        weekly.validate_repo(CCW)


@pytest.mark.parametrize("ref", DENIED_FORMS)
def test_git_auth_gives_no_credential_for_a_hands_off_repo(ref):
    env = {"GITHUB_TOKEN": "x"}
    for call in (lambda: git_auth.git_auth_env(ref, environ=env),
                 lambda: git_auth.github_clone_env(ref),
                 lambda: git_auth.resolved_github_token(env, repo=ref)):
        with pytest.raises(git_auth.GitAuthError) as caught:
            call()
        assert caught.value.reason == "hands_off_repo"
    assert git_auth.git_auth_env(f"https://github.com/{CONTROL}", environ=env)


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_a_disguised_spelling_is_refused_at_claim_and_credential(spelling):
    denied, control = spelling.format(**DENIED_NAMES), spelling.format(**CONTROL_NAMES)
    env = {"GITHUB_TOKEN": "x"}
    assert claim_refusal(_ticket(CONTROL, description=f"repo: {denied}")) == REFUSED
    with pytest.raises(git_auth.GitAuthError):
        git_auth.git_auth_env(denied, environ=env)
    assert claim_refusal(_ticket(CONTROL, description=f"repo: {control}")) is None
    assert git_auth.git_auth_env(control, environ=env)


def test_a_reference_encoded_too_deeply_to_read_is_refused():
    buried = "https://github.com/CleanExpo/CCW%" + "25" * 40 + "2DCRM"
    assert claim_refusal(_ticket(CONTROL, description=f"repo: {buried}")) == REFUSED


@pytest.mark.parametrize("labels,description", [
    (("pi-dev:autonomous", "repo:CleanExpo/CCW-repo:CRM"), ""),
    (("pi-dev:autonomous",), "repo:CleanExpo/CCW-repo:CRM"),
])
def test_the_rule_reads_an_override_exactly_as_the_poller_does(labels, description):
    ticket = _ticket(CONTROL, labels=labels, description=description)
    assert autonomy._extract_repo_url(ticket) == CCW
    assert claim_refusal(ticket) == REFUSED


@pytest.mark.asyncio
async def test_no_server_clone_or_reclone_starts_git(monkeypatch, tmp_path):
    calls: list[tuple] = []

    async def fake_run_cmd(*args, **_kwargs):
        calls.append(args)
        return 1, "", "fake"

    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(session_phases.config, "WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(session_phases, "run_cmd", fake_run_cmd)
    monkeypatch.setattr(session_phases.persistence, "save_session", lambda _s: None)
    monkeypatch.setattr(session_phases, "em", lambda *_a, **_k: None)
    monkeypatch.setattr(orchestration_run, "em", lambda *_a, **_k: None)
    url = f"https://github.com/{CCW}"
    parent = BuildSession(repo_url=url)
    assert await orchestration_run.clone_parent(parent, fake_run_cmd, git_auth.git_auth_env) is None
    session = BuildSession(repo_url=url)
    assert await session_phases._reclone_sandbox(session) is False
    assert await session_phases._phase_clone(BuildSession(repo_url=url), "") is False
    assert calls == []
    assert (parent.error, "hands_off_repo" in session.error) == ("hands_off_repo", True)


@pytest.mark.asyncio
async def test_autopr_refuses_before_any_git_call(monkeypatch, tmp_path):
    async def no_git(*_a, **_k):
        raise AssertionError("autopr must not run git for a hands-off repository")

    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(autopr, "_SCAN_WORKSPACE", tmp_path)
    monkeypatch.setattr(autopr, "_git", no_git)
    monkeypatch.setattr(autopr, "_load_fixable_findings", lambda _pid: {
        "dependencies": [{"auto_fixable": True, "file_path": "package.json"}],
    })
    result = await autopr.run_autopr({"id": "ccw-crm", "repo": CCW})
    assert "hands_off_repo" in str(result)


def test_burndown_neither_reads_nor_claims_hands_off_work(monkeypatch):
    rows = [{"project_id": "p-ccw", "name": "ccw", "team_id": "t", "repo_url": f"https://github.com/{CCW}"},
            {"project_id": "p-ra", "name": "ra", "team_id": "t", "repo_url": f"https://github.com/{CONTROL}"}]
    nodes = [{"id": "ok", "description": ""},
             {"id": "override", "description": f"repo: {CCW}"}]
    asked: list[str] = []

    def fake_gql(_key, _query, variables):
        asked.append(variables["projectId"])
        return {"project": {"issues": {"nodes": [dict(n) for n in nodes]}}}

    monkeypatch.setattr(burndown.autonomy, "_load_portfolio_projects", lambda: rows)
    monkeypatch.setattr(burndown.autonomy, "_gql", fake_gql)
    assert [i["id"] for i in burndown.fetch_p3_candidates("k")] == ["ok"]
    assert asked == ["p-ra"]


def test_delivery_collector_keeps_both_names_out_of_scope():
    refs = [("cleanexpo/ccw-crm", 1), ("cleanexpo/ccw-warehouse", 2), (CONTROL.lower(), 3)]
    kept, dropped = delivery_collect.in_scope(refs, {r for r, _ in refs})
    assert (kept, dropped) == ([(CONTROL.lower(), 3)], 2)


def test_one_owner_drives_the_server_paths(monkeypatch):
    from app.server import hands_off_repos

    planted = "planted-third-repo"
    monkeypatch.setattr(hands_off_repos, "HANDS_OFF_NAMES",
                        hands_off_repos.HANDS_OFF_NAMES | {planted})
    ref = f"CleanExpo/{planted}"
    assert claim_refusal(_ticket(CONTROL, description=f"repo: {ref}")) == REFUSED
    with pytest.raises(git_auth.GitAuthError):
        git_auth.git_auth_env(ref, environ={"GITHUB_TOKEN": "x"})
    assert delivery_collect.in_scope([(ref, 1)], {ref}) == ([], 1)
