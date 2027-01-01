"""
conftest.py — shared pytest fixtures for Pi-CEO unit tests.
"""
import datetime as dt
import os
import sys
from collections.abc import Iterator

import pytest

# RA-8247: tests put temp paths into whitespace-split strings (a cron trigger's `script`,
# an unquoted `cd`), so a TMPDIR holding a space, such as `/Volumes/MacBook SSD EXT/...`,
# failed them locally while CI (TMPDIR=/tmp) stayed green, and blocked the pre-push gate.
# Such a TMPDIR is replaced with the system /tmp before anything reads it; children inherit it.
if " " in __import__("tempfile").gettempdir():
    os.environ["TMPDIR"] = os.path.realpath("/tmp")
    __import__("tempfile").tempdir = None

# Set required env vars before any app imports
os.environ.setdefault("TAO_PASSWORD", "test-password-ci")
os.environ.setdefault("TAO_SESSION_SECRET", "test-session-secret-32-chars-xxxx")
os.environ.setdefault("TAO_EVALUATOR_ENABLED", "false")
# RA-7802: a real runner starts its agent once to prove it can work. Unit tests
# fake the agent, so the gate is off here; test_mesh_node_health turns it back on.
os.environ.setdefault("MESH_PREFLIGHT", "0")
os.environ.setdefault("MESH_SELF_UPDATE", "0")  # never fetch or check out code from a unit test
os.environ.setdefault("MESH_VERSION_GATE", "0")  # the claim-path version gate fetches origin; tests inject a fake
# RA-7798: runner tests leave agents unstoppable on purpose; never record them in the node's real file.
os.environ["MESH_LEFT_RUNNING"] = os.path.join(__import__("tempfile").mkdtemp(prefix="mesh-left-"), "left.json")


@pytest.fixture(autouse=True)
def _fresh_left_running_record(tmp_path, monkeypatch):
    """Each test gets its own record: one test's unstoppable agent must not block another's update."""
    path = tmp_path / "mesh-left-running.json"
    monkeypatch.setenv("MESH_LEFT_RUNNING", str(path))
    module = sys.modules.get("left_running")
    if module is not None:
        monkeypatch.setattr(module, "PATH", path)
        monkeypatch.setattr(module, "_UNRECORDED", [False])


@pytest.fixture(autouse=True)
def _isolated_brain_vault(tmp_path, monkeypatch):
    """UNI-3351: no test reaches the machine's real 2nd Brain vault or its Obsidian REST bridge.

    On a machine that holds the vault, the Margot and analyst tests wrote real pages into
    its Wiki/analyst folder. Every reader takes these values from swarm.config at call
    time, so this is the one place they are redirected. The folders are not created, as on
    CI, where no vault exists. A test that needs its own values sets them after this runs.

    This fixture must never be the first importer of swarm.config. The module caches every
    setting at import, and tests set their own environment and then rely on a lazy first
    import (tests/test_analyst.py sets TAO_ANALYST_ENABLED that way). So the environment the
    module reads is always redirected, and its attributes only when it is already imported.

    The table below is the whole rule. tests/test_vault_isolation.py reads swarm/config.py
    and fails when it finds an OBSIDIAN_ or BRAIN environment name that has no row here, so
    a new setting cannot be added there without being covered here. The fixture returns the
    table so that test checks the rows really applied, not a copy.
    """
    vault = tmp_path / "brain-vault"
    settings = {  # environment name swarm.config reads -> (its attribute, the value for this test)
        "BRAIN1_WIKI_DIR": ("BRAIN1_WIKI_DIR", str(vault / "Wiki")),
        "OBSIDIAN_VAULT": ("OBSIDIAN_VAULT", str(vault)),
        "OBSIDIAN_URL": ("OBSIDIAN_BASE_URL", "http://127.0.0.1:1"),  # nothing listens here
        "OBSIDIAN_REMOTE_URL": ("OBSIDIAN_REMOTE_URL", ""),  # empty: no remote REST bridge
        "OBSIDIAN_REMOTE_IP": ("OBSIDIAN_REMOTE_IP", ""),
        "BRAIN_HOST_TAILNET": ("BRAIN_HOST_TAILNET", ""),  # empty: cannot refill the remote URL
        "OBSIDIAN_TOKEN": ("OBSIDIAN_TOKEN", ""),  # no inherited credential reaches any bridge
    }
    config = sys.modules.get("swarm.config")
    for env_name, (attribute, value) in settings.items():
        monkeypatch.setenv(env_name, value)
        if config is not None:
            monkeypatch.setattr(config, attribute, value)
    return settings


@pytest.fixture(autouse=True)
def _no_live_claude_auth_probe(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Readiness starts a background `claude auth status`; unit tests never run the real CLI."""
    from app.server import claude_auth_probe
    claude_auth_probe.reset()
    monkeypatch.setattr(claude_auth_probe, "_schedule", lambda: None)
    yield
    claude_auth_probe.reset()


_REAL_JEV_LEDGER =os.path.expanduser("~/.local/state/jev/spend.sqlite")


def _ledger_fingerprint():
    try:
        st = os.stat(_REAL_JEV_LEDGER)
        return (st.st_size, st.st_mtime_ns)
    except FileNotFoundError:
        return None


_REAL_JEV_LEDGER_AT_START = _ledger_fingerprint()


@pytest.fixture(autouse=True)
def _isolated_jev_spend_ledger(tmp_path, monkeypatch):
    """Fake Jev calls are recorded too; they must never reach the machine's real spend ledger."""
    monkeypatch.setenv("JEV_SPEND_LEDGER", str(tmp_path / "jev-spend.sqlite"))
    monkeypatch.delenv("JEV_DAILY_CAP_USD", raising=False)


@pytest.fixture(autouse=True)
def _gemini_price_date(monkeypatch):
    """Judge the dated Gemini price list on a fixed day, not on the day the suite runs.

    Live code must refuse to send once its prices expire, so on 01/01/2027 every test that
    sends through the fake transport failed with no code change. A test about expiry sets
    its own date, after this runs.
    """
    gemini = sys.modules.get("jev_platform.gemini")
    if gemini is not None:
        monkeypatch.setattr(gemini, "today", lambda: dt.date(2026, 10, 1))


@pytest.fixture(autouse=True)
def _no_ambient_provider_routing(monkeypatch):
    """Run every test as CI does: with no API-key or provider-override variables.

    provider_policy refuses when any of these is set in the process. A test run
    started from inside a Claude Code session (the release gate's push hook)
    inherits that session's variables, so eight policy tests failed there and
    passed on GitHub. A test that needs one sets it itself, after this runs.
    """
    from app.server.provider_policy import CLAUDE_ROUTING_ENV, CODEX_ROUTING_ENV

    for key in CLAUDE_ROUTING_ENV + CODEX_ROUTING_ENV:
        monkeypatch.delenv(key, raising=False)


def pytest_sessionfinish(session, exitstatus):
    if _ledger_fingerprint() != _REAL_JEV_LEDGER_AT_START:
        session.exitstatus = 1
        print(f"\nFAIL: the test run changed the real Jev spend ledger {_REAL_JEV_LEDGER}")


@pytest.fixture(autouse=True)
def _fresh_mesh_queue_cache():
    """RA-7910: claim/self shares one Linear read per TTL; never let it leak between tests."""
    module = sys.modules.get("app.server.mesh_queue_cache")
    if module is not None:
        module.reset()
    yield
    module = sys.modules.get("app.server.mesh_queue_cache")
    if module is not None:
        module.reset()


@pytest.fixture
def legacy_loopback_ollama_transport(monkeypatch):
    """Ollama-removal STAGE 1 (founder ruling 21/10/2026) took the loopback-Ollama
    allowance out of provider_policy, so every Ollama dispatch now fails closed.
    The Ollama adapters themselves are deleted in STAGE 2. Until then, tests of
    those adapters' own mechanics (HTTP decoding, identity evidence, dispatch)
    opt in to this stub, which restores the old loopback-only rule for "ollama"
    and delegates every other provider to the real policy. The real policy's
    refusal is pinned by tests/test_provider_policy_margot_free.py.
    """
    from urllib.parse import urlsplit

    from app.server import provider_policy

    real = provider_policy.require_transport

    def require_transport(provider, **kw):
        if provider != "ollama":
            return real(provider, **kw)
        url = kw.get("endpoint_url")
        endpoint = urlsplit(url if url is not None else
                            (os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434"))
        if endpoint.scheme not in {"http", "https"} or endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise provider_policy.ProviderPolicyError("subscription_only: unverified remote Ollama transport")
        return {"billing_class": "local", "auth_verified": True, "source": "loopback_transport"}

    monkeypatch.setattr(provider_policy, "require_transport", require_transport)
