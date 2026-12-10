"""Prove mode's scripts give the decisions the verdict rules promise. Offline: no network, no keys.

Each test pins one rule from references/prove-mode.md, so loosening the rule in a script fails here.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(*args, stdin=None):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True,
                          input=stdin, timeout=60)


def board(rows):
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    out = run(HERE / "prove_scoreboard.py", f.name, "--json")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def verdict(i, overall):
    return {"id": f"c{i}", "overall": overall, "criteria": {"accuracy": overall}, "challenger_defects": []}


def test_fewer_than_eight_cases_is_not_evidence():
    b = board([verdict(i, "challenger") for i in range(7)])
    assert b["decision"].startswith("not enough evidence"), b


def test_two_to_one_wins_is_a_ship_candidate():
    b = board([verdict(i, "challenger") for i in range(8)] + [verdict(9, "current")])
    assert b["overall"] == [8, 1, 0] and b["decision"].startswith("ship candidate"), b


def test_close_result_is_not_a_ship():
    b = board([verdict(i, "challenger") for i in range(5)] + [verdict(i, "current") for i in range(5, 9)])
    assert not b["decision"].startswith("ship"), b


def test_order_disagreement_is_a_tie():
    """The mock judge always picks A, so the two orders disagree and every case must tie."""
    with tempfile.TemporaryDirectory() as t:
        cases = Path(t) / "cases.jsonl"; out = Path(t) / "v.jsonl"
        cases.write_text("".join(json.dumps({"id": f"c{i}", "task": "t", "context": "x",
                                             "criteria": [{"key": "accuracy", "description": "d"}],
                                             "current": "a", "challenger": "b"}) + "\n" for i in range(8)))
        r = run(HERE / "prove_judge.py", cases, "--out", out, "--provider", "mock")
        assert r.returncode == 0, r.stderr
        rows = [json.loads(l) for l in out.read_text().splitlines()]
        assert len(rows) == 8 and all(x["overall"] == "tie" and not x["consistent"] for x in rows), rows


def test_judge_refuses_to_run_without_a_model():
    with tempfile.TemporaryDirectory() as t:
        cases = Path(t) / "c.jsonl"; cases.write_text("")
        r = run(HERE / "prove_judge.py", cases, "--out", Path(t) / "v.jsonl", "--provider", "openai")
        assert r.returncode != 0 and "--model is required" in (r.stderr + r.stdout)


def test_judge_offers_no_api_key_gateway_and_defaults_to_codex():
    with tempfile.TemporaryDirectory() as t:
        cases = Path(t) / "c.jsonl"; cases.write_text("")
        r = run(HERE / "prove_judge.py", cases, "--out", Path(t) / "v.jsonl", "--provider", "openrouter")
        assert r.returncode != 0 and "invalid choice" in r.stderr, r.stderr
        r = run(HERE / "prove_judge.py", "--help")
        assert "{codex,openai,anthropic,mock}" in r.stdout, r.stdout


def test_quote_check_catches_an_invented_quote():
    with tempfile.TemporaryDirectory() as t:
        corpus = Path(t) / "src.txt"; corpus.write_text("The meeting moved to Tuesday at 10am.")
        quotes = Path(t) / "q.txt"; quotes.write_text("moved to Tuesday\nmoved to Friday\n")
        r = run(HERE / "prove_checks.py", "quotes", quotes, "--corpus", corpus, "--json")
        data = json.loads(r.stdout)
        text = json.dumps(data)
        assert "Friday" in text and r.returncode != 0, (r.returncode, data)


def test_mostly_ties_is_not_a_ship():
    b = board([verdict(i, "challenger") for i in range(2)] + [verdict(i, "tie") for i in range(2, 10)])
    assert b["overall"] == [2, 0, 8] and b["decision"].startswith("mostly ties"), b


def _judge_module():
    spec = importlib.util.spec_from_file_location("prove_judge", HERE / "prove_judge.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def test_malformed_judge_replies_are_rejected():
    j = _judge_module()
    good = {"criteria": {"accuracy": {"winner": "A", "reason": "r"}}, "overall": "B",
            "overall_reason": "r", "defects_A": [], "defects_B": ["d"]}
    assert j.validate(json.loads(json.dumps(good)), ["accuracy"]) == good
    bad_cases = [
        {**good, "criteria": {"accuracy": {"winner": "INVALID", "reason": "r"}}},
        {**good, "criteria": {"accuracy": {"winner": "A"}}},
        {**good, "criteria": {}},
        {**good, "overall": "C"},
        {**good, "defects_A": "not a list"},
        {**good, "defects_B": [1]},
        {**good, "extra": 1},
    ]
    for case in bad_cases:
        try:
            j.validate(case, ["accuracy"])
        except RuntimeError:
            continue
        raise AssertionError(f"accepted malformed reply {case}")
    try:
        j.to_side("INVALID", True)
    except RuntimeError:
        pass
    else:
        raise AssertionError("to_side accepted an unknown verdict")


# The stand-in `codex` checks the whole argument contract prove_judge.py relies on, then
# writes a valid verdict to the -o file. Any missing argument makes it exit 3.
FAKE_CODEX = """import json, os, sys
a = sys.argv[1:]
def need(cond, why):
    if not cond:
        print("fake codex: " + why, a, file=sys.stderr); sys.exit(3)
need(a and a[0] == "exec", "first argument must be exec")
for flag in ("--skip-git-repo-check", "--ephemeral"):
    need(flag in a, "missing " + flag)
for flag in ("--sandbox", "-C", "--output-schema", "-o"):
    need(flag in a and a.index(flag) + 1 < len(a), "missing " + flag)
need(a[a.index("--sandbox") + 1] == "read-only", "sandbox must be read-only")
need(os.path.isdir(a[a.index("-C") + 1]), "-C must name a folder")
schema = json.load(open(a[a.index("--output-schema") + 1]))
need("criteria" in schema.get("properties", {}), "schema must be the verdict schema")
need(a[-1] == "-", "prompt must come on stdin")
need("impartial expert evaluator" in sys.stdin.read(), "stdin must carry the judge prompt")
v = {"criteria": {"accuracy": {"winner": "A", "reason": "r"}}, "overall": "A",
     "overall_reason": "r", "defects_A": [], "defects_B": []}
open(a[a.index("-o") + 1], "w").write(json.dumps(v))
"""


def test_codex_provider_reads_the_schema_bound_reply_from_codex_exec():
    # Offline: proves the default provider calls codex read-only, schema-bound, prompt on stdin,
    # and parses its reply. POSIX only (the stand-in is a shebang script); CI runs on Linux.
    import os
    if os.name == "nt":
        print("SKIP test_codex_provider_reads_the_schema_bound_reply_from_codex_exec: POSIX stand-in")
        return
    with tempfile.TemporaryDirectory() as t:
        bindir = Path(t) / "bin"; bindir.mkdir()
        # A shell wrapper, not a shebang: a shebang line breaks when the interpreter path has
        # spaces (the CI mirror's venv lives under "/Volumes/Mini Mini 2T Storage/...").
        script = bindir / "fake_codex.py"
        script.write_text(FAKE_CODEX)
        fake = bindir / "codex"
        fake.write_text("#!/bin/sh\n" + f'exec "{sys.executable}" "{script}" "$@"' + "\n")
        fake.chmod(0o755)
        cases = Path(t) / "c.jsonl"
        cases.write_text(json.dumps({"id": "c1", "task": "t", "criteria": [{"key": "accuracy", "description": "d"}],
                                     "context": "x", "current": "a", "challenger": "b",
                                     "current_vendor": "anthropic", "challenger_vendor": "anthropic"}) + "\n")
        out = Path(t) / "v.jsonl"
        env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""))
        r = subprocess.run([sys.executable, str(HERE / "prove_judge.py"), str(cases), "--out", str(out)],
                           capture_output=True, text=True, timeout=60, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        row = json.loads(out.read_text().splitlines()[0])
        # A wins in both orders, so current wins first and challenger wins second: a tie.
        assert row["overall"] == "tie" and row["raw_orders"] == ["current", "challenger"], row


def _judge_refusal(case_extra, *flags):
    with tempfile.TemporaryDirectory() as t:
        case = {"id": "c1", "task": "t", "criteria": [{"key": "accuracy", "description": "d"}],
                "context": "x", "current": "a", "challenger": "b", **case_extra}
        cases = Path(t) / "c.jsonl"
        cases.write_text(json.dumps(case) + "\n")
        out = Path(t) / "v.jsonl"
        r = run(HERE / "prove_judge.py", cases, "--out", out, *flags)
        return r, out.exists()


def test_judge_refuses_a_contestant_from_its_own_vendor():
    # The default judge is GPT via codex, so a GPT-made output may not be judged by it.
    # It must stop before any judging call, not record a verdict.
    for extra in ({"current_vendor": "OpenAI", "challenger_vendor": "anthropic"},
                  {"current_vendor": "anthropic", "challenger_vendor": "codex"}):
        r, wrote = _judge_refusal(extra)
        assert r.returncode != 0 and "vendor" in r.stderr.lower() and not wrote, (extra, r.stderr)
    r, wrote = _judge_refusal({"current_vendor": "claude", "challenger_vendor": "anthropic"},
                              "--provider", "anthropic", "--model", "m")
    assert r.returncode != 0 and "vendor" in r.stderr.lower() and not wrote, r.stderr


def test_judge_refuses_cases_without_vendor_provenance():
    r, wrote = _judge_refusal({})
    assert r.returncode != 0 and "vendor" in r.stderr.lower() and not wrote, r.stderr
    j = _judge_module()
    assert j.vendor_conflict("mock", {}) is None  # the pipeline mock is never evidence


if __name__ == "__main__":  # run-estate-checks runs this file directly: every test must execute
    import traceback
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001 - report every failure, then exit non-zero
            failed += 1
            print(f"FAIL {name}\n{traceback.format_exc()}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
