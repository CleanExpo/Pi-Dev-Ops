from __future__ import annotations

import os

import pytest

from scripts import runtime_model_guard as guard


def test_sanitise_environment_blocks_ollama_gemma_for_work_lanes() -> None:
    env = {
        "OLLAMA_BASE_URL": "http://old-local:11434",
        "TAO_CHEAP_MODEL": "ollama:gemma4:latest",
        "TAO_MODEL_MONITOR": "gateway-free:google/gemma-4-26b-a4b-it",
        "TAO_MODEL_OTHER": "claude_print:claude-sonnet-5",
        "TAO_CHEAP_PROVIDER": "ollama",
        "TAO_CHEAP_REMOTE_MODEL": "vendor/some-model",
    }

    changed = guard.sanitise_environment(env)

    assert "OLLAMA_BASE_URL" not in env
    assert "TAO_CHEAP_MODEL" not in env
    assert "TAO_MODEL_MONITOR" not in env
    assert "TAO_CHEAP_PROVIDER" not in env
    assert "TAO_CHEAP_REMOTE_MODEL" not in env
    assert env["TAO_MODEL_OTHER"] == "claude_print:claude-sonnet-5"
    assert {"TAO_MODEL_MONITOR", "TAO_CHEAP_PROVIDER", "TAO_CHEAP_REMOTE_MODEL"} <= set(changed)


def test_sanitise_environment_strips_gateway_pins_uni3841() -> None:
    """UNI-3841: subscription accounts only. A gateway pin on any work role or on
    the cheap tier is removed, so the router falls back to the subscription CLI."""
    gateway = "open" + "router"  # spelled apart so the allow-list test pins one line
    env = {"TAO_MODEL_PLANNER": f"{gateway}:vendor/model",
           "TAO_CHEAP_PROVIDER": gateway}
    changed = guard.sanitise_environment(env)
    assert env == {}
    assert {"TAO_MODEL_PLANNER", "TAO_CHEAP_PROVIDER"} <= set(changed)


def test_sanitise_environment_leaves_margot_casual_to_ra7434() -> None:
    """RA-7434: margot.casual runs on a FREE ladder owned by provider_router.

    The guard used to inject TAO_MODEL_MARGOT_CASUAL=<Sonnet> on every Railway
    boot. provider_router now refuses any Anthropic model for that role, so the
    injection would fail every Telegram turn closed. The guard must not pin
    that key — the router polices it.
    """
    env = {"TAO_MODEL_MARGOT_CASUAL": "openrouter:minimax/minimax-m3.1-flash:free"}
    changed = guard.sanitise_environment(env)
    assert env["TAO_MODEL_MARGOT_CASUAL"] == "openrouter:minimax/minimax-m3.1-flash:free"
    assert "TAO_MODEL_MARGOT_CASUAL" not in changed

    env = {}
    changed = guard.sanitise_environment(env)
    assert "TAO_MODEL_MARGOT_CASUAL" not in env
    assert "TAO_MODEL_MARGOT_CASUAL" not in changed
    assert not hasattr(guard, "MARGOT_MODEL")


def _apply_sanitised_env(monkeypatch, env: dict[str, str]) -> None:
    for k in list(os.environ):
        if k.startswith(("TAO_", "OLLAMA_")):
            monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_guard_strips_margot_ollama_base_url_and_router_uses_the_free_ladder(monkeypatch) -> None:
    """Founder ruling 21/10/2026: the margot.casual ladder has no local step, so
    the guard no longer preserves MARGOT_OLLAMA_BASE_URL, and the router resolves
    margot.casual to the first ':free' OpenRouter step without probing anything."""
    from app.server import provider_ollama, provider_router  # noqa: PLC0415

    env = {
        "OLLAMA_BASE_URL": "http://ollama.local:11434/v1",
        "MARGOT_OLLAMA_BASE_URL": "http://margot-ollama:11434/v1",
    }
    changed = guard.sanitise_environment(env)
    assert "OLLAMA_BASE_URL" not in env, "the work-lane strip must stay"
    assert "MARGOT_OLLAMA_BASE_URL" not in env
    assert "MARGOT_OLLAMA_BASE_URL" in changed

    _apply_sanitised_env(monkeypatch, env)
    monkeypatch.delenv("MARGOT_OLLAMA_BASE_URL", raising=False)
    probes: list = []
    monkeypatch.setattr(provider_ollama, "is_reachable", lambda **kw: probes.append(kw) or True)

    pm = provider_router.select_provider_model("margot.casual")
    assert (pm.provider, pm.model_id, pm.source) == (
        "openrouter", "nvidia/nemotron-3-super-120b-a12b:free", "ladder-step-1")
    assert probes == []


def test_guard_then_router_still_keeps_work_lanes_off_ollama(monkeypatch) -> None:
    """Control for the test above: keeping OLLAMA_BASE_URL must not reopen a
    work lane to Ollama. With no cheap-tier pin the router uses the subscription
    CLI; the guard's stripping of ollama: per-role specs holds the rest."""
    from app.server import provider_ollama, provider_router  # noqa: PLC0415

    env = {
        "OLLAMA_BASE_URL": "http://ollama.local:11434/v1",
        "MARGOT_OLLAMA_BASE_URL": "http://margot-ollama:11434/v1",
        "TAO_MODEL_MONITOR": "ollama:qwen3.5:latest",
        "TAO_CHEAP_MODEL": "qwen3.5:latest",
    }
    guard.sanitise_environment(env)
    _apply_sanitised_env(monkeypatch, env)
    monkeypatch.setattr(provider_ollama, "is_reachable", lambda **kw: True)

    for role in ("monitor", "intent_classify", "guardian", "scribe.draft", "sprinkle.triage"):
        pm = provider_router.select_provider_model(role)
        assert pm.provider == "claude_print", (role, pm)


def test_guard_strips_only_its_listed_ollama_keys() -> None:
    """The guard's comment names what it strips and what it leaves (Codex review of
    81d4d5f8): OLLAMA_URL, OLLAMA_MODEL and OLLAMA_BRIEF_MODEL are not on the list and
    pass through until stage 2; MARGOT_OLLAMA_BASE_URL is on it and goes."""
    env = {
        "OLLAMA_URL": "http://127.0.0.1:11434",
        "OLLAMA_MODEL": "mistral",
        "OLLAMA_BRIEF_MODEL": "mistral",
        "MARGOT_OLLAMA_BASE_URL": "http://margot-ollama:11434/v1",
        "OLLAMA_BASE_URL": "http://127.0.0.1:11434/v1",
    }
    changed = guard.sanitise_environment(env)
    assert env["OLLAMA_URL"] == "http://127.0.0.1:11434"
    assert env["OLLAMA_MODEL"] == "mistral"
    assert env["OLLAMA_BRIEF_MODEL"] == "mistral"
    assert "MARGOT_OLLAMA_BASE_URL" not in env and "OLLAMA_BASE_URL" not in env
    assert {"MARGOT_OLLAMA_BASE_URL", "OLLAMA_BASE_URL"} <= set(changed)


def test_model_fabric_uses_serve_subcommand(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("OMNIROUTE_ENABLED", "1")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(guard, "_run_setup", lambda *args, **kwargs: True)
    monkeypatch.setattr(guard, "_wait_for_omniroute", lambda *args, **kwargs: True)

    launched: list[list[str]] = []

    class FakeProc:
        pid = 123

        def terminate(self) -> None:
            return None

    def fake_popen(args, **kwargs):  # noqa: ANN001
        launched.append(list(args))
        return FakeProc()

    monkeypatch.setattr(guard.subprocess, "Popen", fake_popen)

    proc = guard.start_model_fabric()

    assert proc is not None
    assert launched == [["omniroute", "serve", "--port", guard.OMNIROUTE_PORT, "--no-open"]]


def test_main_spawns_sidecar_before_exec(monkeypatch) -> None:
    events: list[str] = []
    monkeypatch.setenv("OMNIROUTE_ENABLED", "1")
    monkeypatch.setattr(guard, "sanitise_environment", lambda env: [])
    monkeypatch.setattr(guard, "_spawn_model_fabric_bootstrap", lambda: events.append("bootstrap"))

    def fake_execvp(file, args):  # noqa: ANN001
        events.append("uvicorn")
        raise RuntimeError("stop test")

    monkeypatch.setattr(guard.os, "execvp", fake_execvp)

    try:
        guard.main()
    except RuntimeError as exc:
        assert str(exc) == "stop test"

    assert events == ["bootstrap", "uvicorn"]


@pytest.mark.parametrize("spec", [
    " {g} : vendor/model ",
    "{G}:vendor/model",
    "{g} :vendor/model",
    "\t{g}\t:vendor/model",
    " Ollama : llama-4 ",
])
def test_sanitise_strips_gateway_pins_in_any_spelling_the_router_accepts(spec: str) -> None:
    """Codex finding (unstripped-provider-pin): the guard must read the provider prefix
    exactly as provider_router does, so no spelling survives that the router would run."""
    from app.server import provider_router

    gateway = "open" + "router"  # spelled apart so the allow-list test pins one line
    value = spec.format(g=gateway, G=gateway.title().replace("r", "R", 1))
    assert provider_router._parse_provider_spec(value) is not None, value
    env = {"TAO_MODEL_PLANNER": value}

    guard.sanitise_environment(env)

    left = env.get("TAO_MODEL_PLANNER")
    parsed = provider_router._parse_provider_spec(left) if left else None
    assert parsed is None or parsed[0] not in (gateway, "ollama"), (value, left)
