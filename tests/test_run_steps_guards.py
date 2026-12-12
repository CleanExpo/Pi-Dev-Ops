"""tests/test_run_steps_guards.py - UNI-2800 Slice 1: the guards on mesh/run_steps.py's exits.

Non-regular and unreachable paths, a bank pattern that does not compile, a closed stderr, bounded redaction
time, and a mutant per guard proving its test goes red. Split from tests/test_run_steps.py (file length).
Python 3.9 safe, never imports app.server (L5). Synthetic values only (public repo).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "mesh"))
sys.path.insert(0, str(ROOT / "tests"))

import run_steps as rs  # noqa: E402
import scripts.secret_bank as bank  # noqa: E402
from mutation_harness import assert_goes_red  # noqa: E402
from run_steps_helpers import assistant, dump_lines  # noqa: E402


def _run(tmp_path, lines, name="t.jsonl"):
    dump_lines(tmp_path / name, lines)
    return rs.run_steps(str(tmp_path / name))


# --- paths that exist but are not a readable regular file -------------------------------------------


def _outcome_within(path, seconds):
    """Run run_steps(path) in a child process; its outcome, or 'HUNG' when it does not return in time."""
    code = ("import sys; sys.path[:0] = [%r, %r]; import run_steps; print(run_steps.run_steps(%r)['outcome'])"
            % (str(ROOT), str(ROOT / "mesh"), str(path)))
    try:
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return "HUNG"
    return done.stdout.strip()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes on this OS")
def test_a_path_that_is_not_a_regular_file_is_unreadable_and_never_blocks(tmp_path):
    fifo = tmp_path / "pipe.jsonl"
    os.mkfifo(str(fifo))
    assert _outcome_within(fifo, 20) == "unreadable"
    if os.path.exists("/dev/zero"):
        assert _outcome_within("/dev/zero", 20) == "unreadable"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission and symlink semantics")
def test_a_path_that_exists_but_cannot_be_reached_is_unreadable_not_no_transcript(tmp_path):
    loop = tmp_path / "loop.jsonl"
    os.symlink(str(loop), str(loop))
    assert rs.run_steps(str(loop))["outcome"] == "unreadable"
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "t.jsonl").write_text(json.dumps(assistant("SYNTH-x")) + "\n")
    locked.chmod(0)
    try:
        if os.access(str(locked / "t.jsonl"), os.R_OK):
            pytest.skip("running with privileges that ignore directory permissions")
        assert rs.run_steps(str(locked / "t.jsonl"))["outcome"] == "unreadable"
    finally:
        locked.chmod(0o700)


# --- bank and stderr guards -----------------------------------------------------------------


def test_a_bank_pattern_that_does_not_compile_refuses_as_bank_incomplete(tmp_path, monkeypatch, capsys):
    broken = [(r"(unclosed", tag) if tag == "AWS_KEY" else (p, tag) for p, tag in bank.REDACTION_BANK]
    monkeypatch.setattr(bank, "REDACTION_BANK", broken)
    result = _run(tmp_path, [assistant("SYNTH-x")])
    assert (result["outcome"], result["steps"]) == ("bank_incomplete", [])
    err = capsys.readouterr().err
    assert err.startswith("mesh:") and "does not compile" in err and len(err.strip().splitlines()) == 1


def test_a_closed_stderr_does_not_break_the_call(tmp_path, monkeypatch):
    class Closed:
        def write(self, _text):
            raise ValueError("I/O operation on closed file")

        def flush(self):
            raise ValueError("I/O operation on closed file")

    monkeypatch.setattr(sys, "stderr", Closed())
    result = _run(tmp_path, [assistant("SYNTH-one"), "{not json"])
    assert result["outcome"] == "partial" and [s["text"] for s in result["steps"]] == ["SYNTH-one"]


RUN_STEPS = "mesh/run_steps.py"
_COMPILE_GUARD = "    except (re.error, TypeError, ValueError):\n"
_WARN_GUARD = ('    try:\n        print("mesh: " + message, file=sys.stderr)\n'
               '    except Exception:  # noqa: BLE001 - a closed stderr must not break the claim path\n        pass\n')
_REG_GUARD = "        if not stat.S_ISREG(os.fstat(fd).st_mode):\n"
_ABSENT_GUARD = '    except FileNotFoundError:\n        return "no_transcript"\n    except (OSError, ValueError, TypeError):\n'


@pytest.mark.parametrize("target, old, new", [
    ("test_a_bank_pattern_that_does_not_compile_refuses_as_bank_incomplete", _COMPILE_GUARD,
     "    except (TypeError, ValueError):\n"),
    ("test_a_closed_stderr_does_not_break_the_call", _WARN_GUARD, '    print("mesh: " + message, file=sys.stderr)\n'),
    ("test_a_path_that_is_not_a_regular_file_is_unreadable_and_never_blocks", _REG_GUARD, "        if False:\n"),
    ("test_a_path_that_exists_but_cannot_be_reached_is_unreadable_not_no_transcript", _ABSENT_GUARD,
     '    except OSError:\n        return "no_transcript"\n    except (ValueError, TypeError):\n'),
], ids=["compile", "stderr", "regular-file", "unreachable"])
def test_mutant_each_guard_removed_turns_its_test_red(target, old, new):
    if target.endswith("never_blocks") and not hasattr(os, "mkfifo"):
        pytest.skip("no named pipes on this OS")
    if target.endswith("not_no_transcript") and os.name != "posix":
        pytest.skip("POSIX permission and symlink semantics")
    assert old in (ROOT / RUN_STEPS).read_text(encoding="utf-8")
    assert_goes_red("test_run_steps_guards.py", target, [(RUN_STEPS, old, new)])


# --- redaction time ---------------------------------------------------------------------------


def test_redaction_is_bounded_in_time_on_repeated_secret_prefixes(tmp_path):
    """Every field is redacted whole before the cap, so one slow pattern stalls the claim path. Each line is one
    1 MB field made of a bank sample's opening repeated (no closing part), the shape that makes a backtracking
    pattern retry at every start: run_steps must finish every file well inside the limit."""
    import run_steps_helpers as helpers
    fillers = ["eyJ", "eyJa", "eyJ" + "a" * 11 + ".", " eyJ" + "a" * 11 + "."]
    for _label, text, _body in helpers.samples():
        fillers += [text[: max(1, len(text) // 2)], text[:-1]]
    for index, filler in enumerate(fillers):
        field = filler * (1024 * 1024 // len(filler))
        dump_lines(tmp_path / ("slow-%d.jsonl" % index), [assistant([{"type": "text", "text": field}])])
    code = ("import sys, glob; sys.path[:0] = [%r, %r]; import run_steps\n"
            "for p in sorted(glob.glob(%r)): print(run_steps.run_steps(p)['outcome'])"
            % (str(ROOT), str(ROOT / "mesh"), str(tmp_path / "slow-*.jsonl")))
    try:
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        pytest.fail("redaction did not finish %d 1 MB fields within 120 s" % len(fillers))
    assert done.stdout.split() == ["ok"] * len(fillers), done.stderr[-2000:]


# --- review round 1 (codex, 7d0afdc1): a secret of a bank entry's own shape must not survive ----------------


def _text_of(tmp_path, field, name):
    return json.dumps(_run(tmp_path, [assistant([{"type": "text", "text": field}])], name))


def test_a_private_key_block_ends_only_at_an_end_line_of_its_own_type(tmp_path):
    head = "-----BEGIN RSA PRIVATE KEY-----\nSYNTHbodyAAAA\n-----END EC PRIVATE KEY-----\nSYNTHKEYTAILMARKER0001\n"
    closed = _text_of(tmp_path, "before " + head + "-----END RSA PRIVATE KEY-----\nSYNTHafterMARK", "k1.jsonl")
    assert "SYNTHKEYTAILMARKER0001" not in closed and "SYNTHafterMARK" in closed
    unclosed = _text_of(tmp_path, "before " + head + "SYNTHKEYTAILMARKER0002 to the end", "k2.jsonl")
    assert "SYNTHKEYTAILMARKER" not in unclosed and "before" in unclosed


@pytest.mark.parametrize("part", ["user", "password", "host"])
def test_a_connection_uri_is_redacted_whatever_the_length_of_its_parts(tmp_path, part):
    for size in (255, 256, 257, 1000, 5000):
        filler = "SYNTHURIMARK" + "a" * size
        user, password, host = (filler if part == p else "u" for p in ("user", "password", "host"))
        stored = _text_of(tmp_path, "dsn=postgresql://%s:%s@%s.local/db next" % (user, password, host), "u%d.jsonl" % size)
        assert "SYNTHURIMARK" not in stored and "next" in stored, (part, size)


def test_no_redaction_pattern_has_an_upper_bound_that_a_longer_secret_escapes():
    """The class behind both findings above: a quantifier {m,n} on a secret part exempts every longer secret."""
    allowed = {r"[a-z0-9+.-]{0,20}"}  # the URI scheme name, not secret material
    for pattern, tag in bank.REDACTION_BANK:
        for found in re.finditer(r"(\[[^\]]*\]|\.)\{\d+,\d+\}", pattern):
            assert found.group(0) in allowed, (tag, found.group(0))


def test_a_line_longer_than_the_limit_counting_its_newline_is_skipped(tmp_path):
    room = rs.MAX_LINE_BYTES - len(b'{"type":"assistant","message":{"content":""}}\n')
    fits = b'{"type":"assistant","message":{"content":"' + b"a" * room + b'"}}'
    over = b'{"type":"assistant","message":{"content":"' + b"a" * (room + 1) + b'"}}'
    dump_lines(tmp_path / "fits.jsonl", [fits])
    dump_lines(tmp_path / "over.jsonl", [over, assistant("SYNTH-after")])
    assert rs.run_steps(str(tmp_path / "fits.jsonl"))["lines_skipped"] == 0
    result = rs.run_steps(str(tmp_path / "over.jsonl"))
    assert (result["lines_skipped"], [s["text"] for s in result["steps"]]) == (1, ["SYNTH-after"])


def test_tool_ids_that_share_their_first_200_characters_link_to_their_own_call(tmp_path):
    first, second = "x" * 200 + "A", "x" * 200 + "B"
    calls = assistant([{"type": "tool_use", "id": first, "name": "Bash", "input": {"command": "SYNTH-c"}},
                       {"type": "tool_use", "id": second, "name": "Read", "input": {"file_path": "SYNTH-p"}}])
    results = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": first, "content": "SYNTH-r1"},
        {"type": "tool_result", "tool_use_id": second, "content": "SYNTH-r2"}]}}
    steps = [s for s in _run(tmp_path, [calls, results])["steps"] if s["kind"] == "tool_result"]
    assert [(s["tool"], s["call"]) for s in steps] == [("Bash", 0), ("Read", 1)]


@pytest.mark.parametrize("forged", [
    "x -----END RSA PRIVATE KEY----- y",  # its own type, mid-line (review round 2)
    "-----END EC PRIVATE KEY-----",  # another type, on its own line (review round 1)
    "x-----END RSA PRIVATE KEY-----",  # its own type, glued to body text
], ids=["inline", "other-type", "glued"])
def test_only_an_end_line_of_its_own_type_closes_a_private_key_block(tmp_path, forged):
    """The class behind rounds 1 and 2: the block's end must not be suppliable from inside the block. Only a line
    that starts (after spaces) with the END header of the same key type closes it; anything else runs to field end."""
    field = "-----BEGIN RSA PRIVATE KEY-----\nSYNTHbody\n" + forged + "\nSYNTHKEYTAIL0003\n   -----END RSA PRIVATE KEY-----\nSYNTHafter"
    stored = _text_of(tmp_path, field, "f.jsonl")
    assert "SYNTHKEYTAIL" not in stored and "SYNTHafter" in stored


SHAPES = {  # pre-round-3 probes: each leaked through the round-2 patterns (JWT ones through every round)
    "uri-empty-user": "redis://:SYNTHPWMARK@host:6379/0",
    "uri-glued-underscore": "x_postgres://u:SYNTHPWMARK@h/db",
    "uri-glued-digit": "9postgres://u:SYNTHPWMARK@h/db",
    "uri-quote-in-password": "postgres://u:SYNTHPW'SYNTHPWMARK@h/db",
    "uri-dquote-in-password": 'postgres://u:SYNTHPW"SYNTHPWMARK@h/db',
    "uri-angle-in-password": "postgres://u:SYNTHPW<SYNTHPWMARK@h/db",
    "uri-token-as-user": "https://SYNTHPWMARK@git.example/repo",
    "jwt-unsigned": "eyJhbGciOiJub25lIn0.eyJTWU5USFBXTUFSSyI6MX0.",  # base64url of {"SYNTHPWMARK":1}
    "jwt-short-signature": "eyJhbGciOiJIUzI1NiJ9.eyJTWU5USFBXTUFSSyI6MX0.abc",
    "jwt-two-segments": "eyJhbGciOiJIUzI1NiJ9.eyJTWU5USFBXTUFSSyI6MX0",
    "uri-slash-in-password": "postgres://u:pa/SYNTHPWMARK@h/db",
    "uri-glued-quote": 'cmd="postgres://u:pa/x\'SYNTHPWMARK@h/db"',
    "key-tail-on-end-line": "-----BEGIN RSA PRIVATE KEY-----\nSYNTHbody\n-----END RSA PRIVATE KEY-----SYNTHPWMARK",
    "key-lowercase-label": "-----BEGIN rsa PRIVATE KEY-----\nSYNTHPWMARK\n-----END rsa PRIVATE KEY-----",
    "key-pgp-block": "-----BEGIN PGP PRIVATE KEY BLOCK-----\nSYNTHPWMARK\n-----END PGP PRIVATE KEY BLOCK-----",
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_every_probed_credential_shape_is_redacted(tmp_path, shape):
    stored = _text_of(tmp_path, "lead " + SHAPES[shape] + "\nSYNTHnextline", shape + ".jsonl")
    assert "SYNTHPWMARK" not in stored and "eyJTWU5USFBXTUFSSyI6MX0" not in stored and "SYNTHnextline" in stored


@pytest.mark.parametrize("hostile", ["a://" * (5 * 1024 * 1024 // 4), "a://" * (5 * 1024 * 1024 // 4) + "@x",
                                     ("x://u:" + "p/" * 200 + " ") * (5 * 1024 * 1024 // 407)], ids=["no-at", "at-end", "slashes"])
def test_the_uri_token_redaction_is_linear_on_5mb(hostile):
    """Lead ruling before round 3: the URI entry redacts the whole whitespace-bounded token, so it must start only
    at a token start and decide "://" and "@" once per token, never once per "://" inside it."""
    pattern = next(re.compile(p) for p, tag in bank.REDACTION_BANK if tag == "CONNECTION_URI")
    started = time.time()
    pattern.sub("[X]", hostile)
    assert time.time() - started < 20
