#!/usr/bin/env python3
"""Mutation control for orchestrator.py and install_orchestrator.py (spec AC-2).

Each mutant breaks one safety property in a temp copy of the script; its named test must fail
against that copy. The unmutated copy must pass the whole suite first. Exit 0 only when every
mutant is caught. A test that cannot be made to fail is not a control.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "orchestrator.py")
INSTALLER = os.path.join(HERE, "..", "install", "install_orchestrator.py")

MUTANTS = [
    ("hard-stop-removed", '    if os.path.exists(cfg["hard_stop"]):', "    if False:",
     "test_hard_stop_never_opens_board"),
    ("run-lock-no-op", "        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)", "        pass",
     "test_run_lock_blocks_second_instance"),
    ("board-read-swallowed", '                row["error"] = "board_unreadable: %s" % type(e).__name__',
     '                d = {"jobs": []}', "test_malformed_board_is_reported_not_empty"),
    ("mount-check-removed", '        if not cfg["is_mounted"](cfg["volume"]):', "        if False:",
     "test_unmounted_volume_never_reads_board_or_creates_dirs"),
    ("probe-output-kept", '        lanes[name] = {"state": st, "reason": rs}',
     '        lanes[name] = {"state": st, "reason": rs, "raw": out}', "test_probe_output_never_reaches_disk"),
    ("escaping-removed", '    return _MD.sub(r"\\\\\\1", html.escape(" ".join(str(text).split()), quote=True))[:160]',
     "    return str(text)", "test_titles_are_escaped"),
    ("finally-row-removed", "        append_row(cfg, row)\n    return row", "        pass\n    return row",
     "test_crash_mid_run_still_writes_row"),
    ("deadman-threshold-ignored", "    if age is not None and age <= STALE_AFTER_S:", "    if True:",
     "test_deadman_flags_stale_log"),
    ("missing-priority-default-removed", '    p = j.get("priority")', '    p = j["priority"]',
     "test_missing_priority_is_ranked_last"),
    ("extra-subprocess-call", "def _run(cfg, row):\n", 'def _run(cfg, row):\n    subprocess.run(["/usr/bin/true"])\n',
     "test_every_subprocess_argv_is_allow_listed"),
    ("watcher-exclusion-removed", '             and not str(j.get("id", "")).startswith("W-") and not j.get("filler_key")]',
     '             and not j.get("filler_key")]', "test_watcher_and_filler_jobs_are_not_suggested"),
    ("deadline-swallowable", "class Deadline(BaseException):", "class Deadline(OSError):",
     "test_run_gives_up_on_a_hung_board"),
    ("deadman-deadline-removed", "        signal.alarm(DEADMAN_DEADLINE_S)\n", "        pass\n",
     "test_deadman_gives_up_on_a_hung_mirror"),
    ("allowlist-guard-removed", "    if tuple(argv) not in ALLOWED_ARGV:", "    if False:",
     "test_allow_list_rejects_other_commands"),
    ("hard-link-alias-allowed", "    try:\n        return os.path.samefile(a, b)", "    try:\n        return False",
     "test_outputs_never_overwrite_the_inputs"),
    ("run-path-guard-removed", '    if unsafe_paths(cfg):\n        row["error"] = "unsafe_paths"', '    if False:\n        row["error"] = "unsafe_paths"',
     "test_outputs_never_overwrite_the_inputs"),
    ("pc-probe-posix-only", '"pc", "exit 0")', '"pc", "true")', "test_pc_probe_command_runs_on_windows_and_posix"),
    ("launchd-path-removed", '        "EnvironmentVariables": {"PATH": launchd_path()},\n', "",
     "test_launchd_path_finds_user_local_bin_first", "installer"),
    ("launchd-path-local-bin-last",
     '    return ":".join([os.path.join(HOME, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin",\n'
     '                     "/usr/bin", "/bin", "/usr/sbin", "/sbin"])',
     '    return ":".join(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin",\n'
     '                     os.path.join(HOME, ".local", "bin")])',
     "test_launchd_path_finds_user_local_bin_first", "installer"),
    ("interpreter-xcode-shim", '        "ProgramArguments": [interpreter(), SCRIPT] + extra,',
     '        "ProgramArguments": ["/usr/bin/python3", SCRIPT] + extra,',
     "test_plists_run_a_real_python_not_the_xcode_shim", "installer"),
    ("interpreter-ignores-exec-bit", "        if os.path.isfile(path) and os.access(path, os.X_OK):",
     "        if os.path.isfile(path):", "test_interpreter_skips_missing_and_non_executable_candidates",
     "installer"),
    ("mirror-refusal-crashes-run", "    except OSError as e:\n        return \"failed: %s\" % type(e).__name__",
     "    except ValueError as e:\n        return \"failed: %s\" % type(e).__name__",
     "test_refused_mirror_keeps_the_run_result"),
    ("mirror-refusal-hides-board-error", "    except OSError as e:\n        return \"failed: %s\" % type(e).__name__",
     "    except ValueError as e:\n        return \"failed: %s\" % type(e).__name__",
     "test_refused_mirror_does_not_hide_the_board_error"),
    ("deadman-mirror-unguarded", "            write_mirror(cfg, banner + \"\\n\" + body)",
     "            atomic_write(t, banner + \"\\n\" + body)", "test_deadman_survives_a_refused_mirror"),
]

# target -> (source file, test module, variable the test module reads to load the mutated copy)
TARGETS = {
    "orchestrator": (SCRIPT, "test_orchestrator", "ORCH_UNDER_TEST"),
    "installer": (INSTALLER, "test_install", "ORCH_INSTALLER_UNDER_TEST"),
}


def run_tests(path, name=None, target="orchestrator"):
    _, module, var = TARGETS[target]
    env = dict(os.environ, **{var: path})
    cmd = [sys.executable, "-m", "unittest"] + (["-k", name] if name else []) + [module]
    p = subprocess.run(cmd, cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def caught(rc, out, test):
    """A mutant is caught only when its named test ran and itself failed.

    A non-zero exit alone is not enough: a mutant that cannot be imported (syntax error,
    missing name) also exits non-zero, with no test run, and would read as caught.
    """
    ran = re.search(r"^Ran (\d+) tests? in ", out, re.M)
    named = re.search(r"^(FAIL|ERROR): %s \(" % re.escape(test), out, re.M)
    return rc != 0 and bool(ran) and int(ran.group(1)) >= 1 and bool(named)


def main():
    srcs = {t: open(v[0]).read() for t, v in TARGETS.items()}
    work = tempfile.mkdtemp(prefix="orch-mutants-")
    failures = []
    try:
        for target, (source, _, _) in TARGETS.items():
            clean = os.path.join(work, "clean-" + os.path.basename(source))
            shutil.copy(source, clean)
            rc, out = run_tests(clean, target=target)
            print("unmutated %s suite exit=%d" % (target, rc))
            if rc != 0:
                print(out[-2000:])
                return 1
        for mutant in MUTANTS:
            label, find, replace, test = mutant[:4]
            target = mutant[4] if len(mutant) > 4 else "orchestrator"
            src = srcs[target]
            if src.count(find) != 1:
                failures.append(label)
                print("%-34s ANCHOR MISSING (found %d times)" % (label, src.count(find)))
                continue
            mutated = src.replace(find, replace)
            try:
                compile(mutated, label, "exec")
            except SyntaxError as e:
                failures.append(label)
                print("%-34s INVALID MUTANT (%s)" % (label, e.msg))
                continue
            path = os.path.join(work, "m-%s.py" % label)
            with open(path, "w") as f:
                f.write(mutated)
            rc, out = run_tests(path, test, target)
            ok = caught(rc, out, test)
            print("%-34s %s exit=%d (%s)" % (label, "CAUGHT" if ok else "SURVIVED", rc, test))
            if not ok:
                failures.append(label)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("mutants caught %d/%d" % (len(MUTANTS) - len(failures), len(MUTANTS)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
