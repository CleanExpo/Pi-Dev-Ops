"""RA-8732: production may already serve a newer main commit; nothing else may pass."""
import io
import json
import types
import urllib.error
from pathlib import Path

import pytest

from scripts import smoke_revision
from scripts.deployment_ancestry import newer_on_main
from scripts.deployment_revision import wait_for_revision

OLD, SHA, NEW, NEWEST = "0" * 40, "a" * 40, "b" * 40, "c" * 40
ORDER = [OLD, SHA, NEW, NEWEST]
ROOT = Path(__file__).parents[1]


def newer(expected, observed):
    return ORDER.index(observed) > ORDER.index(expected)


def wait(fetch, expected=SHA, **kwargs):
    ticks = iter(range(50))
    kwargs.pop("timeout", None)
    return wait_for_revision(fetch, expected, timeout=3, interval=1,
                             monotonic=lambda: next(ticks), sleep=lambda _: None, **kwargs)


def health(revision, status=200):
    return lambda: (status, {"revision": revision})


def test_newer_revision_is_returned_as_the_verified_one():
    assert wait(health(NEW), accept_newer=newer) == NEW


def test_older_revision_still_fails():
    with pytest.raises(TimeoutError):
        wait(health(OLD), accept_newer=newer)


def test_newer_revision_fails_when_not_asked_for():
    with pytest.raises(TimeoutError):
        wait(health(NEW))


@pytest.mark.parametrize("status,revision", [(503, NEW), (401, NEW), (200, "b" * 7), (200, None)])
def test_unhealthy_or_unreadable_revision_is_never_checked(status, revision):
    with pytest.raises(TimeoutError):
        wait(health(revision, status), accept_newer=lambda *_: pytest.fail("must not be asked"))


# ── the GitHub answer ─────────────────────────────────────────────────────────

class GitHub:
    """Answers /compare/{base}...{head}; an unknown pair raises like a 404."""

    def __init__(self, answers):
        self.answers, self.requests = answers, []

    def __call__(self, request, timeout):
        assert timeout
        self.requests.append(request)
        answer = self.answers.get(request.full_url.rsplit("/compare/", 1)[1].split("?")[0])
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)
        return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


def ask(answers, token="", observed=NEW):
    github = GitHub(answers)
    return newer_on_main("o/r", token, open_url=github)(SHA, observed), github


AHEAD = {"status": "ahead"}


@pytest.mark.parametrize("main_status", ["ahead", "identical"])
def test_descendant_on_main_is_newer(main_status):
    ok, _ = ask({f"{SHA}...{NEW}": AHEAD, f"{NEW}...main": {"status": main_status}})
    assert ok is True


@pytest.mark.parametrize("status", ["behind", "diverged", "identical", "", None])
def test_anything_but_a_descendant_is_refused(status):
    ok, _ = ask({f"{SHA}...{NEW}": {"status": status}, f"{NEW}...main": AHEAD})
    assert ok is False


@pytest.mark.parametrize("status", ["behind", "diverged", None])
def test_a_descendant_that_is_not_on_main_is_refused(status):
    ok, _ = ask({f"{SHA}...{NEW}": AHEAD, f"{NEW}...main": {"status": status}})
    assert ok is False


@pytest.mark.parametrize("answer", [
    None, OSError("down"), TimeoutError("slow"), b"not json", b"\xff", [], "ahead",
])
def test_no_readable_answer_is_refused(answer):
    ok, _ = ask({f"{SHA}...{NEW}": answer, f"{NEW}...main": AHEAD})
    assert ok is False


def test_a_failed_lookup_is_asked_again():
    answers = {f"{SHA}...{NEW}": OSError("down"), f"{NEW}...main": AHEAD}
    check = newer_on_main("o/r", "", open_url=GitHub(answers))
    assert check(SHA, NEW) is False
    answers[f"{SHA}...{NEW}"] = AHEAD
    assert check(SHA, NEW) is True


def test_a_definite_no_is_asked_once():
    github = GitHub({f"{SHA}...{OLD}": {"status": "behind"}})
    check = newer_on_main("o/r", "", open_url=github)
    assert [check(SHA, OLD) for _ in range(3)] == [False] * 3
    assert len(github.requests) == 1


def test_token_goes_only_to_github_and_not_on_a_redirect():
    _, github = ask({f"{SHA}...{NEW}": AHEAD, f"{NEW}...main": AHEAD}, token="synthetic")
    for request in github.requests:
        assert request.full_url.startswith("https://api.github.com/repos/o/r/compare/")
        assert request.get_header("Authorization") == "Bearer synthetic"
        assert "Authorization" not in request.headers


@pytest.mark.parametrize("repo", ["", "o", "o/r/x", "o/r?x", "../r", "o/.."])
def test_a_bad_repository_name_is_refused_before_any_request(repo):
    with pytest.raises(ValueError):
        newer_on_main(repo, "")


# ── the two smoke callers ─────────────────────────────────────────────────────

def args(accept="o/r"):
    return types.SimpleNamespace(expected_sha=SHA, deployment_timeout=3, password="", accept_newer=accept)


@pytest.fixture
def ancestry(monkeypatch):
    monkeypatch.setattr(smoke_revision, "newer_on_main", lambda repo, token: newer)


def test_backend_smoke_names_the_revision_it_really_checks(ancestry, capsys):
    assert smoke_revision.verify_backend_revision(lambda *a, **k: (200, {"revision": NEW}), args(), wait)
    out = capsys.readouterr().out
    assert NEW in out and SHA in out


def test_backend_smoke_without_the_flag_stays_exact(ancestry):
    assert not smoke_revision.verify_backend_revision(
        lambda *a, **k: (200, {"revision": NEW}), args(""), wait)


def test_a_bad_repository_fails_the_smoke_cleanly(capsys):
    assert not smoke_revision.verify_backend_revision(
        lambda *a, **k: (200, {"revision": SHA}), args("bad"), wait)
    assert "FATAL" in capsys.readouterr().err


class Session:
    def __init__(self, frontend, backend):
        self.serves = {"/api/revision": iter(frontend), "/api/pi-ceo/health": iter(backend)}
        self.last = {}

    def request(self, _method, path, **_kwargs):
        self.last[path] = next(self.serves[path], self.last.get(path))
        return 200, {"revision": self.last[path]}

    def login(self, _password):
        return True


@pytest.mark.parametrize("frontend,backend,ok", [
    ([SHA], [SHA], True),
    ([NEW], [NEW], True),
    ([NEW], [SHA, NEW], True),            # backend still rolling out
    ([SHA, NEW], [NEW], True),            # frontend was the slower one
    ([NEW], [SHA], False),                # never the same revision
    ([SHA], [NEW], False),
    ([OLD], [NEW], False),
    ([NEW], [NEWEST], False),
])
def test_e2e_needs_both_runtimes_on_one_revision(ancestry, capsys, frontend, backend, ok):
    assert smoke_revision.verify_e2e_revisions(Session(frontend, backend), args(), wait) is ok
    if ok:
        shown = max(frontend + backend, key=ORDER.index)
        assert f"frontend={shown} backend={shown}" in capsys.readouterr().out


def test_e2e_without_the_flag_stays_exact(ancestry):
    assert not smoke_revision.verify_e2e_revisions(Session([NEW], [NEW]), args(""), wait)


@pytest.mark.parametrize("workflow", ["ci.yml", "smoke_test_e2e.yml"])
def test_production_workflow_passes_the_flag_and_a_read_only_token(workflow):
    text = (ROOT / ".github/workflows" / workflow).read_text()
    assert text.count('--accept-newer "$GITHUB_REPOSITORY"') == 1
    assert text.count("GITHUB_TOKEN: ${{ github.token }}") >= 1


def test_the_build_pipeline_smoke_stays_exact():
    assert "--accept-newer" not in (ROOT / "app/server/pipeline_receipts.py").read_text()
