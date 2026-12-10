"""UNI-3841: the weekly loop is paused until it has a subscription-CLI transport."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "weekly_enhancement_loop", ROOT / "scripts" / "weekly_enhancement_loop.py"
)
assert SPEC and SPEC.loader
wel = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wel)


def test_workflow_carries_no_model_gateway_secret_or_schedule():
    """UNI-3835: subscription accounts only. The job may not receive a model API key,
    and with no subscription transport it may not run on a weekly schedule."""
    workflow = (ROOT / ".github" / "workflows" / "weekly-enhancement-loop.yml").read_text()

    assert "API_KEY" not in workflow
    assert "ENHANCE_MODEL_" not in workflow
    assert "schedule:" not in workflow
    assert "workflow_dispatch:" in workflow


def test_run_phase_refuses_without_a_subscription_transport(monkeypatch, tmp_path):
    """The default transport is absent, so a phase stops before any model call."""
    monkeypatch.setattr(wel, "_model_transport", None)

    with pytest.raises(wel.NoModelTransport, match="paused"):
        wel.run_phase("monitor", "fake/model", "scan", tmp_path, 1, {"usd": 0.0})


def test_main_stops_with_plain_message_before_any_repo_work(monkeypatch, tmp_path, caplog):
    calls = []
    monkeypatch.setattr(wel, "_model_transport", None)
    monkeypatch.setattr(wel, "_kill_switch_tripped", lambda: None)
    monkeypatch.setattr(wel, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(wel, "load_repos", lambda: ["CleanExpo/Pi-Dev-Ops"])
    monkeypatch.setattr(wel, "enhance_repo", lambda *a: calls.append(a) or {"outcome": "no-op"})
    monkeypatch.setattr(wel.sys, "argv", ["weekly_enhancement_loop.py"])

    with caplog.at_level("ERROR"):
        assert wel.main() == 2
    assert calls == []
    assert not (tmp_path / "logs").exists()
    assert "paused" in caplog.text and "subscription" in caplog.text


def test_loop_source_names_no_model_gateway():
    source = (ROOT / "scripts" / "weekly_enhancement_loop.py").read_text(encoding="utf-8").lower()

    for marker in ("openrouter", "/v1/messages", "/chat/completions", "api_key"):
        assert marker not in source, marker


@pytest.mark.parametrize("argv, target", [
    (["weekly_enhancement_loop.py"], "load_repos"),
    (["weekly_enhancement_loop.py", "--repo", "CleanExpo/Pi-Dev-Ops"], "validate_repo"),
])
def test_main_refuses_before_reading_the_repo_registry(monkeypatch, caplog, argv, target):
    """Codex finding (preflight-after-repo-read): with no transport the loop must refuse
    before it touches the registry, so a missing registry cannot crash it first."""
    def boom(*_a):
        raise FileNotFoundError("registry missing")

    monkeypatch.setattr(wel, "_model_transport", None)
    monkeypatch.setattr(wel, "_kill_switch_tripped", lambda: None)
    monkeypatch.setattr(wel, target, boom)
    monkeypatch.setattr(wel.sys, "argv", argv)

    with caplog.at_level("ERROR"):
        assert wel.main() == 2
    assert "paused" in caplog.text


def test_launchd_job_has_no_timed_trigger():
    """Codex finding (schedule-left-active): both schedulers are paused, not only GitHub's."""
    import plistlib

    job = plistlib.loads(
        (ROOT / "scripts" / "launchd" / "com.piceo.weekly-enhancement-loop.plist").read_bytes())

    assert "StartCalendarInterval" not in job and "StartInterval" not in job
    assert job.get("RunAtLoad") is False and "KeepAlive" not in job and "WatchPaths" not in job
