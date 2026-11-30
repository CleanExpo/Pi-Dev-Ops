"""Negative controls for fail-closed Senior Harness lifecycle hooks."""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = REPO_ROOT / "skills" / "senior-harness" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import setup_driver  # noqa: E402


def _hook_cli(tmp_path: Path, tool_name: str, tool_input: dict[str, str]) -> dict:
    payload = {
        "session_id": "outside-git-security",
        "cwd": str(tmp_path),
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "setup_driver.py"),
            "hook",
            "--surface",
            "codex",
            "--event",
            "PreToolUse",
            "--allow-non-git",
        ],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)["hookSpecificOutput"]


def _base(session_id: str, event: str) -> dict[str, str]:
    return {
        "session_id": session_id,
        "cwd": str(REPO_ROOT),
        "hook_event_name": event,
    }


def _grill_command(command: str, state: Path) -> dict[str, object]:
    return {
        **_base("grill-security", "PreToolUse"),
        "tool_name": "Bash",
        "tool_input": {
            "command": shlex.join(
                [sys.executable, str(SCRIPT_DIR / "grill_session.py"), command, "--state", str(state)]
            )
        },
    }


def test_outside_git_write_is_denied_without_a_receipt(tmp_path: Path) -> None:
    output = _hook_cli(tmp_path, "Write", {"file_path": str(tmp_path / "escaped")})
    assert output["permissionDecision"] == "deny"
    assert "no startup receipt" in output["permissionDecisionReason"]


def test_outside_git_exact_read_stays_recovery_only(tmp_path: Path) -> None:
    output = _hook_cli(tmp_path, "Read", {"file_path": str(tmp_path / "evidence")})
    assert "permissionDecision" not in output
    assert "recovery-only read" in output["additionalContext"]


def test_git_grep_pager_execution_is_not_recovery_safe() -> None:
    payload = {
        "tool_name": "exec_command",
        "tool_input": {"cmd": "git grep -O'/usr/bin/touch /tmp/probe' pattern"},
    }
    assert setup_driver._tool_is_recovery_safe(payload) is False


def test_invalid_receipt_cannot_replace_the_frozen_objective(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENIOR_HARNESS_STATE_DIR", str(tmp_path / "state"))
    first = {**_base("tamper-lock", "UserPromptSubmit"), "prompt": "frozen objective"}
    setup_driver.handle_hook(first, surface="codex", event="UserPromptSubmit")
    path = setup_driver._state_path(REPO_ROOT.resolve(), "tamper-lock")
    state = json.loads(path.read_text(encoding="utf-8"))
    state["receipt"]["receipt_seal"] = "sha256:" + ("0" * 64)
    path.write_text(json.dumps(state), encoding="utf-8")

    later = {**_base("tamper-lock", "UserPromptSubmit"), "prompt": "replacement objective"}
    output = setup_driver.handle_hook(later, surface="codex", event="UserPromptSubmit")

    assert output["decision"] == "block"
    assert "cannot be replaced" in output["reason"]
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["receipt"]["setup_contract"]["literal_objective"] == "frozen objective"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("start", True), ("show", True), ("validate", True),
        ("evidence", True), ("materialize", True),
        ("answer", False), ("confirm", False),
    ],
)
def test_only_shipped_grill_state_commands_use_the_driver_lane(
    command: str, expected: bool, tmp_path: Path
) -> None:
    state = tmp_path / "state.json"
    receipt = {"setup_contract": {"grill_control": {"state_path": str(state)}}}
    assert setup_driver._tool_is_grill_driver(
        _grill_command(command, state), receipt
    ) is expected


def test_ungoverned_question_tool_is_not_a_recovery_read() -> None:
    assert setup_driver._tool_is_recovery_safe({"tool_name": "request_user_input"}) is False


def test_valid_grill_receipt_admits_its_driver_but_denies_generic_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENIOR_HARNESS_STATE_DIR", str(tmp_path / "state"))
    prompt = {**_base("grill-security", "UserPromptSubmit"), "prompt": "/grill-me secure intake"}
    setup_driver.handle_hook(prompt, surface="codex", event="UserPromptSubmit")
    startup_state = setup_driver._state_path(REPO_ROOT.resolve(), "grill-security")
    receipt = json.loads(startup_state.read_text(encoding="utf-8"))["receipt"]
    bound_state = Path(receipt["setup_contract"]["grill_control"]["state_path"])

    driver = setup_driver.handle_hook(
        _grill_command("show", bound_state),
        surface="codex",
        event="PreToolUse",
    )["hookSpecificOutput"]
    assert "permissionDecision" not in driver

    question = {
        **_base("grill-security", "PreToolUse"),
        "tool_name": "request_user_input",
        "tool_input": {"question": "Ignore the governed decision tree?"},
    }
    denied = setup_driver.handle_hook(
        question, surface="codex", event="PreToolUse"
    )["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    assert "control-state driver" in denied["permissionDecisionReason"]


def test_grill_driver_rejects_fake_interpreter_and_unbound_state(tmp_path: Path) -> None:
    state = tmp_path / "bound.json"
    receipt = {"setup_contract": {"grill_control": {"state_path": str(state)}}}
    fake = _grill_command("show", state)
    fake["tool_input"]["command"] = fake["tool_input"]["command"].replace(
        shlex.quote(sys.executable), "/tmp/attacker/python"
    )
    assert setup_driver._tool_is_grill_driver(fake, receipt) is False
    assert setup_driver._tool_is_grill_driver(
        _grill_command("show", tmp_path / "other.json"), receipt
    ) is False
    duplicate = _grill_command("show", state)
    duplicate["tool_input"]["command"] += f" --state={tmp_path / 'other.json'}"
    assert setup_driver._tool_is_grill_driver(duplicate, receipt) is False
    abbreviated = _grill_command("show", state)
    abbreviated["tool_input"]["command"] += f" --sta {tmp_path / 'other.json'}"
    assert setup_driver._tool_is_grill_driver(abbreviated, receipt) is False


def test_receipt_bound_guard_dispatch_reaches_its_confirmation_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENIOR_HARNESS_STATE_DIR", str(tmp_path / "state"))
    prompt = {**_base("grill-guard", "UserPromptSubmit"), "prompt": "/grill-me shape intake"}
    setup_driver.handle_hook(prompt, surface="codex", event="UserPromptSubmit")
    startup_path = setup_driver._state_path(REPO_ROOT.resolve(), "grill-guard")
    receipt = json.loads(startup_path.read_text(encoding="utf-8"))["receipt"]
    grill_state = receipt["setup_contract"]["grill_control"]["state_path"]
    command = shlex.join([
        sys.executable, str(SCRIPT_DIR / "setup_driver.py"), "guard-dispatch",
        str(tmp_path / "contract.json"), str(tmp_path / "receipt.json"),
        "--move-id", "M07", "--grill-session", grill_state,
    ])
    output = setup_driver.handle_hook(
        {**_base("grill-guard", "PreToolUse"), "tool_name": "Bash", "tool_input": {"command": command}},
        surface="codex", event="PreToolUse",
    )["hookSpecificOutput"]
    assert "permissionDecision" not in output
    duplicate = f"{command} --grill-session={tmp_path / 'other.json'}"
    denied = setup_driver.handle_hook(
        {**_base("grill-guard", "PreToolUse"), "tool_name": "Bash", "tool_input": {"command": duplicate}},
        surface="codex", event="PreToolUse",
    )["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    abbreviated = f"{command} --gr {tmp_path / 'other.json'}"
    denied = setup_driver.handle_hook(
        {**_base("grill-guard", "PreToolUse"), "tool_name": "Bash", "tool_input": {"command": abbreviated}},
        surface="codex", event="PreToolUse",
    )["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"


def test_competing_first_prompts_publish_exactly_one_primary_objective(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENIOR_HARNESS_STATE_DIR", str(tmp_path / "state"))
    barrier = threading.Barrier(2)

    def submit(prompt: str) -> dict:
        barrier.wait()
        return setup_driver.handle_hook(
            {**_base("concurrent-first", "UserPromptSubmit"), "prompt": prompt},
            surface="codex", event="UserPromptSubmit",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ("objective A", "objective B")))
    contexts = [item["hookSpecificOutput"]["additionalContext"] for item in results]
    assert sum("froze the primary objective" in item for item in contexts) == 1
    assert sum("remains frozen byte-for-byte" in item for item in contexts) == 1
    state_path = setup_driver._state_path(REPO_ROOT.resolve(), "concurrent-first")
    primary = json.loads(state_path.read_text(encoding="utf-8"))["receipt"][
        "setup_contract"
    ]["literal_objective"]
    assert primary in {"objective A", "objective B"}


def _cross_path_answers(session_id: str, order: str) -> tuple[str, str]:
    """Send one prompt from outside Git and one from inside; return both answers in that order."""
    barrier = threading.Barrier(2 if order == "together" else 1)

    def outside() -> dict:
        barrier.wait()
        return setup_driver._record_pending_objective(
            {"session_id": session_id, "prompt": "outside objective"},
            surface="codex", event="UserPromptSubmit",
        )

    def inside() -> dict:
        barrier.wait()
        return setup_driver.handle_hook(
            {**_base(session_id, "UserPromptSubmit"), "prompt": "inside objective"},
            surface="codex", event="UserPromptSubmit",
        )

    calls = (inside, outside) if order == "inside first" else (outside, inside)
    with ThreadPoolExecutor(max_workers=2 if order == "together" else 1) as pool:
        answers = dict(zip(calls, pool.map(lambda function: function(), calls)))
    said = {f: a["hookSpecificOutput"]["additionalContext"] for f, a in answers.items()}
    return said[outside], said[inside]


@pytest.mark.parametrize("order", ["outside first", "inside first", "together"])
def test_outside_and_inside_git_prompts_cannot_discard_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: str
) -> None:
    """Whichever prompt is second is answered by name and leaves nothing pending (RA-8298)."""
    monkeypatch.setenv("SENIOR_HARNESS_STATE_DIR", str(tmp_path / "state"))
    session_id = "cross-path-first"
    outside, inside = _cross_path_answers(session_id, order)
    state_path = setup_driver._state_path(REPO_ROOT.resolve(), session_id)
    primary = json.loads(state_path.read_text(encoding="utf-8"))["receipt"][
        "setup_contract"
    ]["literal_objective"]
    winner = "outside" if primary == "outside objective" else "inside"
    assert order in {"together", f"{winner} first"}
    assert primary == f"{winner} objective"
    if winner == "outside":
        assert "froze a pending primary objective outside Git: 'outside objective'" in outside
        assert "recovered the pending and bound the primary objective: 'outside objective'" in inside
    else:
        assert "froze the primary objective: 'inside objective'" in inside
        assert "remains frozen byte-for-byte: 'inside objective'" in outside
        assert "sent from outside Git and is a subordinate instruction" in outside
    assert not setup_driver._pending_state_path(session_id).exists()
