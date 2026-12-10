#!/usr/bin/env python3
"""Tests for check_handover_cmd.py (templates, strategy S3). Plain python3, no pytest needed.

Every known-bad shape from review rounds r1 to r5 has a case and must be refused. A positive corpus
(references/good-commands.txt) must pass. Planted-fault tests then prove the controls can fail:
drop one rule, or widen one slot regex to .*, and a bad shape gets through.
"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "check_handover_cmd.py"
TABLE = HERE.parent / "machines.json"
CORPUS = HERE.parent / "references" / "good-commands.txt"


def load():
    spec = importlib.util.spec_from_file_location("check_handover_cmd", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = load()
MB = "Phills-MacBook-Pro"
MINI = "Phills-Mac-mini"

GOOD_MB = '[ "$(hostname -s)" = Phills-MacBook-Pro ] && git -C /Users/phillmcgurk/Pi-Dev-Ops status'
GOOD_MINI = '[ "$(hostname -s)" = Phills-Mac-mini ] && ls /Users/phill-mac/ops'
G = '[ "$(hostname -s)" = Phills-MacBook-Pro ] && '
R = "git -C /Users/phillmcgurk/Pi-Dev-Ops "
BAD = {
    # name -> (command, machine); every one must be refused
    "tilde": (G + "git -C ~/Pi-Dev-Ops status", "macbook"),
    "home_var": (G + "git -C $HOME/Pi-Dev-Ops status", "macbook"),
    "host_guard": ("git -C /Users/phillmcgurk/Pi-Dev-Ops status", "macbook"),
    "wrong_guard": ('[ "$(hostname -s)" = Phills-Mac-mini ] && git -C /Users/phillmcgurk/Pi-Dev-Ops status', "macbook"),
    "home_prefix": (G + "git -C /Users/phill-mac/Pi-Dev-Ops status", "macbook"),
    # r1: guard text is not a guard unless it is the first command
    "guard_in_argument": ('echo "hostname -s) = Phills-MacBook-Pro" && ls /Users/phillmcgurk', "macbook"),
    "guard_after_action": ('ls /Users/phillmcgurk && [ "$(hostname -s)" = Phills-MacBook-Pro ] && ls /Users/phillmcgurk', "macbook"),
    "guard_in_comment": ('ls /Users/phillmcgurk # [ "$(hostname -s)" = Phills-MacBook-Pro ] &&', "macbook"),
    "guard_not_chained": ('[ "$(hostname -s)" = Phills-MacBook-Pro ] ; ls /Users/phillmcgurk', "macbook"),
    "guard_or_branch": (G + "ls /Users/phillmcgurk || ls /Users/phillmcgurk/x", "macbook"),
    "second_hostname": (G + "echo hostname -s && ls /Users/phillmcgurk", "macbook"),
    "tilde_after_colon": (G + "PATH=/usr/bin:~/bin ls /Users/phillmcgurk", "macbook"),
    "tilde_in_arg_middle": (G + "ls /Users/phillmcgurk --x=a:~/b", "macbook"),
    "home_var_after_colon": (G + "PATH=/usr/bin:$HOME/bin ls /Users/phillmcgurk", "macbook"),
    # r2/r3: shells, launchers, code-running subcommands
    "filter_branch": (G + 'git -C /private/tmp/repo filter-branch --tree-filter "echo X" -- --all', "macbook"),
    "submodule_foreach": (G + "git -C /Users/phillmcgurk/r submodule foreach ls", "macbook"),
    "rebase_exec": (G + "git -C /Users/phillmcgurk/r rebase --exec ls main", "macbook"),
    "git_c_alias": (G + "git -c alias.x=!ls status", "macbook"),
    "git_exec_path": (G + "git --exec-path status", "macbook"),
    "gh_api": (G + "gh api user", "macbook"),
    "gh_alias": (G + "gh alias set x ls", "macbook"),
    "git_C_config": (G + "git -C /Users/phillmcgurk/r config core.pager ls", "macbook"),
    "difftool": (G + "git -C /Users/phillmcgurk/r difftool main", "macbook"),
    "git_relative_C": (G + "git -C repo status", "macbook"),
    "worktree_add": (G + "git -C /Users/phillmcgurk/r worktree add /Users/phillmcgurk/x", "macbook"),
    "gh_pr_create": (G + "gh pr create", "macbook"),
    "gh_run_rerun": (G + "gh run rerun 1", "macbook"),
    "git_no_subcommand": (G + "git -C /Users/phillmcgurk/r", "macbook"),
    "upload_pack": (G + "git -C /Users/phillmcgurk/r fetch --upload-pack=ls", "macbook"),
    "newline": (G + "printf a\nprintf SECOND > /Users/phillmcgurk/marker", "macbook"),
    "newline_ls": (G + "ls /Users/phillmcgurk\nls /Users/phillmcgurk", "macbook"),
    "carriage_return": (G + "ls /Users/phillmcgurk\rls /Users/phillmcgurk", "macbook"),
    "tab": (G + "ls\t/Users/phillmcgurk", "macbook"),
    "comment_newline": (G + "ls /Users/phillmcgurk # c\nls /Users/phill-mac", "macbook"),
    "bash_c": (G + 'bash -c "ls /Users/phill-mac"', "macbook"),
    "sh_c": (G + 'sh -c "ls /Users/phill-mac"', "macbook"),
    "eval": (G + 'eval "ls /Users/phill-mac"', "macbook"),
    "env_bash": (G + "env bash /Users/phillmcgurk/x.sh", "macbook"),
    "python_c": (G + 'python3 -c "print(1)"', "macbook"),
    "python_dash": (G + "python3 -m http.server", "macbook"),
    "xargs": (G + "xargs ls /Users/phillmcgurk", "macbook"),
    "redirect": (G + "ls /Users/phillmcgurk > /Users/phillmcgurk/out", "macbook"),
    "pipe": (G + "ls /Users/phillmcgurk | cat", "macbook"),
    "backtick": (G + "ls `pwd`", "macbook"),
    "subst_outside_guard": (G + "ls $(pwd)", "macbook"),
    "semicolon": (G + "ls /Users/phillmcgurk ; ls /Users/phillmcgurk", "macbook"),
    "background_amp": (G + "ls /Users/phillmcgurk & ls /Users/phillmcgurk", "macbook"),
    "backslash": (G + "ls /Users/phillmcgurk\\x", "macbook"),
    "git_dash_c": (G + "git -c core.pager=x -C /Users/phillmcgurk/Pi-Dev-Ops log", "macbook"),
    "path_traversal": (G + "ls /Users/phillmcgurk/../phill-mac/x", "macbook"),
    "relative_path": (G + "ls Pi-Dev-Ops/x", "macbook"),
    "empty_step": (G + "ls /Users/phillmcgurk && && ls /Users/phillmcgurk", "macbook"),
    "unlisted_program": (G + "bash /Users/phillmcgurk/x.sh", "macbook"),
    # r4/r5: other programs' option values must not be understood, only refused
    "diff_output": (G + R + "diff --output=/Users/phill-mac/x", "macbook"),
    "diff_short_o": (G + R + "diff -o /Users/phillmcgurk/x", "macbook"),
    "diff_ext": (G + R + "diff --ext-diff", "macbook"),
    "log_output": (G + R + "log --output=/Users/phillmcgurk/x", "macbook"),
    "show_output": (G + R + "show --output=/Users/phillmcgurk/x", "macbook"),
    "show_abs_ref": (G + R + "show /etc/passwd", "macbook"),
    "ref_dotdot": (G + R + "show a/../b", "macbook"),
    "ref_leading_dash": (G + R + "show -x", "macbook"),
    "pr_flag": (G + "gh pr view 5 --web", "macbook"),
    "unknown_slug": (G + "python3 /Users/phillmcgurk/s.py --repo Evil/Repo --pr 1 --head abcdef1 --wait 9", "macbook"),
    "dashdash_path": (G + R + "diff -- /Users/phillmcgurk/x", "macbook"),
    # r6: spaced paths only in the exact single-quoted rendered form
    "dq_spaced_path": (G + 'git -C "/Volumes/MacBook SSD EXT/x" status', "macbook"),
    "unquoted_spaced_path": (G + "git -C /Volumes/MacBook SSD EXT/x status", "macbook"),
    "quote_inside_quoted": (G + "git -C '/Volumes/a'b' status", "macbook"),
    "dollar_inside_quoted": (G + "git -C '/Volumes/$X/y' status", "macbook"),
    "backtick_inside_quoted": (G + "git -C '/Volumes/`x`/y' status", "macbook"),
    "backslash_inside_quoted": (G + "git -C '/Volumes/a\\b/y' status", "macbook"),
    "quoted_dotdot": (G + "git -C '/Volumes/MacBook SSD EXT/../x' status", "macbook"),
    "quoted_wrong_home": (G + "git -C '/Users/phill mac/x' status", "macbook"),
    "double_space_guard_bypass": ('[ "$(hostname -s)" = Phills-MacBook-Pro ] &&  ls /Users/phillmcgurk;ls', "macbook"),
}


def codes(command, machine, **kw):
    code, msgs = M.check(command, machine, **kw)
    return code, " | ".join(m for _, m in msgs)


def corpus():
    table = json.loads(TABLE.read_text())
    out = []
    for ln in CORPUS.read_text().splitlines():
        if ln.strip() and not ln.startswith("#"):
            machine, cmd = ln.split(" ", 1)
            out.append((machine, f'[ "$(hostname -s)" = {table[machine]["hostname"]} ] && {cmd}'))
    return out


def test_good_shapes_pass():
    assert codes(GOOD_MB, "macbook")[0] == 0, codes(GOOD_MB, "macbook")
    assert codes(GOOD_MINI, "mini")[0] == 0, codes(GOOD_MINI, "mini")


def test_positive_corpus_passes():
    """Real handover commands must pass on their own machine (r4: the checker refused git refs)."""
    lines = corpus()
    assert len(lines) >= 12, "the corpus must hold the real commands"
    for machine, full in lines:
        code, why = codes(full, machine)
        assert code == 0, (machine, full, why)
    assert {m for m, _ in lines} == {"macbook", "mini"}


def test_every_template_is_exercised_by_the_corpus():
    steps = [s for _, full in corpus() for s in full.split(" && ")[1:]]
    for text in M.step_templates():
        rx = M.compile_step(text)
        assert any(rx.fullmatch(s) for s in steps), f"no corpus line uses the template: {text}"


def test_every_template_renders_and_passes():
    sample = {"repo": "/Users/phillmcgurk/Pi-Dev-Ops", "path": "/Users/phillmcgurk/Pi-Dev-Ops",
              "script": "/Users/phillmcgurk/x.py", "ref": "HEAD~1", "ref2": "HEAD", "pr": "990", "n": "5",
              "sha": "03cac9d2", "fields": "state,isDraft", "slug": "CleanExpo/Pi-Dev-Ops"}
    for name in M.templates():
        cmd = M.render("macbook", name, sample)
        assert codes(cmd, "macbook")[0] == 0, (name, cmd)


def test_each_bad_shape_is_refused_with_a_reason():
    failures = []
    for name, (cmd, machine) in BAD.items():
        code, why = codes(cmd, machine)
        if code != 1 or not why:
            failures.append(f"{name}: code {code}")
    assert not failures, "; ".join(failures)


def test_reasons_name_the_fix():
    assert "~" in codes(*BAD["tilde"])[1]
    assert "/Users/phillmcgurk" in codes(*BAD["home_prefix"])[1]
    assert "Phills-MacBook-Pro" in codes(*BAD["host_guard"])[1]


def test_unknown_machine_is_a_usage_error():
    code, why = codes(GOOD_MB, "toaster")
    assert code == 2 and "toaster" in why


def test_empty_command_is_refused():
    assert codes("   ", "macbook")[0] == 1


def test_unparseable_command_is_refused_not_passed():
    assert codes(G + 'ls "/Users/phillmcgurk/x', "macbook")[0] == 1


def fake_ssh(tmp, exit_code):
    p = Path(tmp) / f"ssh{exit_code}"
    p.write_text(f"#!/bin/sh\nexit {exit_code}\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return [str(p)]


def test_probe_local_existing_and_missing():
    with tempfile.TemporaryDirectory() as d:
        real = M.machines
        M.machines = lambda: {**real(), "macbook": {**real()["macbook"], "home": d}}
        try:
            ok = f'[ "$(hostname -s)" = {MB} ] && ls {d}'
            assert codes(ok, "macbook", probe=True, this_host=MB)[0] == 0
            gone = f'[ "$(hostname -s)" = {MB} ] && ls {d}/nope'
            code, why = codes(gone, "macbook", probe=True, this_host=MB)
            assert code == 1 and "nope" in why, (code, why)
        finally:
            M.machines = real


def test_probe_without_flag_does_not_look():
    gone = f'[ "$(hostname -s)" = {MB} ] && ls /Volumes/definitely/not/here'
    assert codes(gone, "macbook", probe=False)[0] == 0


def test_probe_remote_uses_ssh_and_reads_its_answer():
    cmd = f'[ "$(hostname -s)" = {MINI} ] && ls /Volumes/Storage/x'
    with tempfile.TemporaryDirectory() as d:
        assert codes(cmd, "mini", probe=True, this_host=MB, ssh_cmd=fake_ssh(d, 0))[0] == 0
        code, why = codes(cmd, "mini", probe=True, this_host=MB, ssh_cmd=fake_ssh(d, 1))
        assert code == 1 and "/Volumes/Storage/x" in why


def test_probe_unreachable_is_unknown_never_pass():
    cmd = f'[ "$(hostname -s)" = {MINI} ] && ls /Volumes/Storage/x'
    with tempfile.TemporaryDirectory() as d:
        code, why = codes(cmd, "mini", probe=True, this_host=MB, ssh_cmd=fake_ssh(d, 255))
        assert code == 3 and "UNKNOWN" in why, (code, why)
    cmd2 = f'[ "$(hostname -s)" = {MB} ] && ls /Volumes/x'
    code, why = codes(cmd2, "macbook", probe=True, this_host=MINI)
    assert code == 3 and "UNKNOWN" in why, (code, why)


def run_cli(args, stdin=""):
    return subprocess.run([sys.executable, str(SCRIPT)] + args, input=stdin, capture_output=True,
                          text=True, env={**os.environ, "HOME": tempfile.gettempdir()})


def test_cli_exit_codes_and_streams():
    r = run_cli(["--machine", "macbook"], GOOD_MB)
    assert r.returncode == 0 and "OK" in r.stdout, (r.returncode, r.stdout, r.stderr)
    cmd, machine = BAD["tilde"]
    r = run_cli(["--machine", machine], cmd)
    assert r.returncode == 1 and "REFUSED" in r.stdout, (r.returncode, r.stdout)
    r = run_cli(["--machine", "toaster"], GOOD_MB)
    assert r.returncode == 2
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
        f.write(GOOD_MINI)
    r = run_cli(["--machine", "mini", "--file", f.name])
    os.unlink(f.name)
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_render_mode_prints_a_command_the_checker_accepts():
    r = run_cli(["--machine", "macbook", "--render", "git-fetch-merge", "repo=/Users/phillmcgurk/pdo-worktrees/pr-990"])
    assert r.returncode == 0, (r.stdout, r.stderr)
    cmd = r.stdout.strip()
    assert cmd.startswith(G) and cmd.count("pdo-worktrees/pr-990") == 2, cmd
    assert codes(cmd, "macbook")[0] == 0
    bad = run_cli(["--machine", "macbook", "--render", "git-status", "repo=~/x"])
    assert bad.returncode == 1 and "REFUSED" in bad.stdout
    bad = run_cli(["--machine", "macbook", "--render", "no-such-template"])
    assert bad.returncode == 1


def test_spaced_path_renders_quoted_and_passes():
    p = "/Volumes/MacBook SSD EXT/uni3365-work"
    r = run_cli(["--machine", "macbook", "--render", "git-status", f"repo={p}"])
    assert r.returncode == 0 and f"-C '{p}' status" in r.stdout, (r.stdout, r.stderr)
    assert codes(r.stdout.strip(), "macbook")[0] == 0
    plain = run_cli(["--machine", "macbook", "--render", "git-status", "repo=/Volumes/x/y"])
    assert "-C /Volumes/x/y status" in plain.stdout
    bad = run_cli(["--machine", "macbook", "--render", "git-status", "repo=/Volumes/a'b"])
    assert bad.returncode == 1


def test_widening_the_quoted_form_lets_a_quote_through():
    bad = G + "git -C '/Volumes/a'b' status"
    assert M.check(bad, "macbook")[0] == 1
    real = dict(M.SLOT_RE)
    try:
        M.SLOT_RE["repo"] = r"'/[A-Za-z0-9._@ /'-]+'"
        assert M.check(bad, "macbook")[0] == 0, "a widened quoted form should have let the quote through"
    finally:
        M.SLOT_RE.clear()
        M.SLOT_RE.update(real)
    assert M.check(bad, "macbook")[0] == 1


def test_one_table_one_place():
    """fleet.py keeps its own homes: they must agree with machines.json, not drift from it."""
    table = json.loads(TABLE.read_text())
    spec = importlib.util.spec_from_file_location(
        "fleet", HERE.parents[1] / "fleet-compute" / "scripts" / "fleet.py")
    fleet = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fleet)
    for name in ("macbook", "mini"):
        assert fleet.NODES[name]["home"] == table[name]["home"], (name, fleet.NODES[name]["home"])
        assert table[name]["home"] == "/Users/" + table[name]["user"]


# The one shape only this rule refuses. Dropping the rule must let it through.
PRIMARY = {
    "host_guard": ("no_guard", "ls /Users/phillmcgurk"),
    "template": ("unlisted", G + "bash status"),
    "home_prefix": ("wrong_user", G + "ls /Users/phill-mac/x"),
}


def test_every_rule_can_fail():
    """Planted fault: drop one rule, its own shape must stop being refused. Otherwise the test
    for that rule cannot fail and proves nothing."""
    original = M.RULES
    try:
        for rule, (label, cmd) in PRIMARY.items():
            assert M.check(cmd, "macbook")[0] == 1, f"{label}: not refused with all rules on"
            M.RULES = tuple(r for r in original if r[0] != rule)
            assert len(M.RULES) == len(original) - 1, f"no rule named {rule}"
            assert M.check(cmd, "macbook")[0] == 0, f"{label}: still refused with {rule} removed"
            M.RULES = original
        with tempfile.TemporaryDirectory() as d:
            real = M.machines
            M.machines = lambda: {**real(), "macbook": {**real()["macbook"], "home": d}}
            gone = f'[ "$(hostname -s)" = {MB} ] && ls {d}/nope'
            M.RULES = tuple(r for r in original if r[0] != "exists")
            assert len(M.RULES) == len(original) - 1
            assert M.check(gone, "macbook", probe=True, this_host=MB)[0] == 0
            M.machines = real
    finally:
        M.RULES = original
    assert M.check(*BAD["tilde"])[0] == 1  # restored


def test_every_rule_name_is_planted():
    assert {r[0] for r in M.RULES} == set(PRIMARY) | {"exists"}


def test_widening_one_slot_regex_lets_a_bad_shape_through():
    """Planted fault for the templates themselves: the slot regex is the control."""
    bad = G + R + "show --output=/Users/phill-mac/x"
    assert M.check(bad, "macbook")[0] == 1
    real = dict(M.SLOT_RE)
    try:
        M.SLOT_RE["ref"] = ".*"
        assert M.check(bad, "macbook")[0] == 0, "a widened ref slot should have let the bad shape pass"
    finally:
        M.SLOT_RE.clear()
        M.SLOT_RE.update(real)
    assert M.check(bad, "macbook")[0] == 1


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except Exception as exc:  # noqa: BLE001 - report every failure, then exit nonzero
            failed += 1
            print("FAIL", name, type(exc).__name__, str(exc)[:600])
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
