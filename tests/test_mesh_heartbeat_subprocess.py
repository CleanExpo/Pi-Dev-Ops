"""Heartbeat probes must not create visible consoles on Windows."""
import importlib.util
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def heartbeat(monkeypatch):
    # Prevent import-time fallback reads of workstation credentials.
    monkeypatch.setenv("PI_CEO_API_URL", "https://example.invalid")
    monkeypatch.setenv("PI_CEO_API_KEY", "test-only")
    source = Path(__file__).resolve().parents[1] / "mesh" / "heartbeat.py"
    spec = importlib.util.spec_from_file_location("heartbeat_under_test", source)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_probe_hides_windows_console_and_preserves_output(heartbeat):
    run = Mock(return_value=SimpleNamespace(stdout="  ready\n"))
    heartbeat.sys = SimpleNamespace(platform="win32")
    heartbeat.subprocess = SimpleNamespace(run=run, CREATE_NO_WINDOW=0x08000000)

    assert heartbeat._run(["probe", "--status"], timeout=7) == "ready"
    run.assert_called_once_with(
        ["probe", "--status"], capture_output=True, text=True, timeout=7,
        creationflags=0x08000000,
    )


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("probe", 2), OSError("missing")])
def test_failed_windows_probe_remains_best_effort(heartbeat, error):
    run = Mock(side_effect=error)
    heartbeat.sys = SimpleNamespace(platform="win32")
    heartbeat.subprocess = SimpleNamespace(run=run, CREATE_NO_WINDOW=0x08000000)

    assert heartbeat._run(["probe"], timeout=2) == ""
    assert run.call_args.kwargs["creationflags"] == 0x08000000


def _fake_subprocess(popen):
    return SimpleNamespace(
        Popen=popen, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired,
    )


@pytest.mark.parametrize("platform_name", ["linux", "darwin"])
def test_posix_probe_runs_in_its_own_session(heartbeat, monkeypatch, platform_name):
    proc = Mock(returncode=0)
    proc.communicate.return_value = ("  ready\n", "")
    popen = Mock(return_value=proc)
    heartbeat.sys = SimpleNamespace(platform=platform_name)
    monkeypatch.setattr(heartbeat.probe_group, "subprocess", _fake_subprocess(popen))

    assert heartbeat._run(["probe", "--status"], timeout=7) == "ready"
    assert popen.call_args.kwargs["start_new_session"] is True
    assert "creationflags" not in popen.call_args.kwargs
    proc.communicate.assert_called_once_with(timeout=7)


@pytest.mark.parametrize("platform_name", ["linux", "darwin"])
def test_posix_probe_that_cannot_start_remains_best_effort(heartbeat, monkeypatch, platform_name):
    heartbeat.sys = SimpleNamespace(platform=platform_name)
    popen = Mock(side_effect=OSError("missing"))
    monkeypatch.setattr(heartbeat.probe_group, "subprocess", _fake_subprocess(popen))

    assert heartbeat._run(["probe"], timeout=2) == ""
