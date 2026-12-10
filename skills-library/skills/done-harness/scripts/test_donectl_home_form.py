"""The Done gate must admit the donectl command in the form every agent is told to type.

CLAUDE.md and SKILL.md say:  python3 "$HOME/.claude/skills/done-harness/scripts/donectl.py" <sub>
That form was refused while a contract was DRAFT or STALE, at the one moment it is needed
(board card 1PCT-DONE-GATE-HOOK-REFUSES-HOME-DONECTL, 12/11/2026).

    python3 skills/done-harness/scripts/test_donectl_home_form.py     (exit 1 on any failure)

Every case runs through the REAL hook (install/done_mutation_gate.py) as a subprocess with HOME
set explicitly, against a throwaway repo holding a DRAFT contract, so a deny is the gate's own
answer and not an artefact of this test. HOME is a throwaway home whose
.claude/skills/done-harness is a symlink to THIS checkout, so the run judges this branch.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.dirname(HERE)
HOOK = os.path.join(HARNESS, "install", "done_mutation_gate.py")
REL = ".claude/skills/done-harness/scripts/donectl.py"
PY = shlex.quote(sys.executable)
SUBS = ["status", "start x", "lock", "revise x"]


def run(cmd, cwd, env=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)


def make_home(root, name, link=True):
    """A throwaway home. link=True: done-harness is a symlink to this checkout. link=False: a real copy."""
    home = os.path.join(root, name)
    os.makedirs(os.path.join(home, ".claude", "skills"))
    dest = os.path.join(home, ".claude", "skills", "done-harness")
    if link:
        os.symlink(HARNESS, dest)
    else:
        shutil.copytree(HARNESS, dest, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    return home


def hook_rc(command, repo, home):
    env = dict(os.environ, HOME=home, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, HOOK], env=env, capture_output=True, text=True,
                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": repo}))
    return p.returncode


def judge(command, home, cwd=None):
    """THIS checkout's command_is_donectl, with HOME set explicitly (the hook would load the copy in HOME)."""
    code = ("import sys; sys.path.insert(0, %r); import donectl; "
            "sys.exit(0 if donectl.command_is_donectl(%r) else 2)" % (HERE, command))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if home is None:
        env.pop("HOME", None)
    else:
        env["HOME"] = home
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                          cwd=cwd).returncode


def home_for_token(home):
    """What donectl believes the shell's $HOME is (None = it will not guess), HOME set explicitly."""
    code = ("import sys; sys.path.insert(0, %r); import donectl; print(repr(donectl._home_for_script_token()))"
            % HERE)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if home is None:
        env.pop("HOME", None)
    else:
        env["HOME"] = home
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env).stdout.strip()


def main():
    failed = 0
    with tempfile.TemporaryDirectory() as t:
        # the path holds a space on purpose: the throwaway home must work quoted and fail bare
        base = os.path.join(t, "spaced base")
        os.makedirs(base)
        home = make_home(base, "home")
        copy_home = make_home(base, "copy-home", link=False)
        donectl = os.path.join(home, REL)

        repo = os.path.join(t, "repo")
        os.makedirs(repo)
        for c in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "t@t"],
                  ["git", "config", "user.name", "t"]):
            run(c, repo)
        open(os.path.join(repo, "a.txt"), "w").write("a\n")
        run(["git", "add", "-A"], repo)
        run(["git", "commit", "-q", "-m", "i"], repo)
        run([sys.executable, donectl, "init"], repo)
        run([sys.executable, donectl, "start", "home form test"], repo)

        cases = []

        NOT_GIVEN = object()    # h=None must mean "HOME unset", so it cannot also mean "use the default"

        def add(label, command, want, h=NOT_GIVEN, via="hook"):
            cases.append((label, command, want, home if h is NOT_GIVEN else h, via))

        # control: the form the gate already admits, and a plain mutating command it must deny
        for sub in SUBS:
            add("control: absolute path, %s" % sub, "%s %s %s" % (PY, shlex.quote(donectl), sub), 0)
        add("control: a mutating command is denied while DRAFT", "touch should-not-exist", 2)

        # the fix: exact leading $HOME/ or ${HOME}/ on the script-path token, bare or double-quoted
        forms = {
            'double-quoted $HOME': '"$HOME/%s"' % REL,
            'double-quoted ${HOME}': '"${HOME}/%s"' % REL,
            "tilde": "~/%s" % REL,
        }
        for label, tok in forms.items():
            for sub in SUBS:
                add("admit %s, %s" % (label, sub), "%s %s %s" % (PY, tok, sub), 0)
        # a bare $HOME splits on the space in this throwaway home, so the shell would run a different
        # command: refused here, admitted below under a home with no space
        for tok in ("$HOME/%s" % REL, "${HOME}/%s" % REL):
            add("refuse bare %s when HOME holds a space" % tok.split("/")[0], "%s %s status" % (PY, tok), 2)
        # The Mini's TMPDIR holds spaces (~/.zprofile), so the space-free home is built under /tmp, never
        # under tempfile's folder: under a spaced TMPDIR these cases went red (advisor catch, 12/11).
        plain_base = tempfile.mkdtemp(prefix="gate-plainhome-", dir="/tmp") if os.path.isdir("/tmp") else None
        if plain_base:
            plain_home = make_home(plain_base, "home")
            assert " " not in plain_home, plain_home
            for tok in ("$HOME/%s" % REL, "${HOME}/%s" % REL):
                for sub in SUBS:
                    add("admit bare %s, %s" % (tok.split("/")[0], sub), "%s %s %s" % (PY, tok, sub), 0,
                        h=plain_home)
        else:
            print("SKIP admit bare $HOME cases: no /tmp on this machine to hold a space-free home")
        # An interpreter whose path holds a space reaches the gate shell-quoted ('/a b/python3'): the CI mirror
        # ran this suite with such a Python and every $HOME case went red (12/11/2026). The rewrite must find the
        # script token whatever quoting the interpreter token uses; the existing checks still judge the interpreter.
        spaced_py = os.path.join(base, "py bin", "python3")
        os.makedirs(os.path.dirname(spaced_py))
        os.symlink(os.path.realpath(sys.executable), spaced_py)
        for label, interp in (("single-quoted spaced interpreter", shlex.quote(spaced_py)),
                              ("double-quoted spaced interpreter", '"%s"' % spaced_py)):
            for sub in SUBS:
                add("admit %s, double-quoted $HOME, %s" % (label, sub), '%s "$HOME/%s" %s' % (interp, REL, sub), 0)
            add("admit %s with an inert flag" % label, '%s -u "$HOME/%s" status' % (interp, REL), 0)
        add("refuse a double-quoted interpreter that expands", '"$HOME/py bin/python3" "$HOME/%s" status' % REL, 2)
        add("refuse a quoted interpreter that substitutes",
            '"%s$(touch pwned)" "$HOME/%s" status' % (spaced_py, REL), 2)
        add("refuse a spaced interpreter that is not python",
            "%s \"$HOME/%s\" status" % (shlex.quote(os.path.join(base, "evil bin", "sh")), REL), 2)
        add("admit with an inert flag before the path", '%s -u "$HOME/%s" status' % (PY, REL), 0)
        add("admit with trailing data arguments", '%s "$HOME/%s" start "fix bug (issue #1)"' % (PY, REL), 0)

        # must stay refused
        d = '"$HOME/%s"' % REL
        evil = os.path.join(base, "evil")  # a symlink back to the harness: only a '..' rule refuses it
        os.makedirs(os.path.join(evil, ".claude", "skills"))
        os.symlink(HARNESS, os.path.join(evil, ".claude", "skills", "done-harness"))
        add("refuse single-quoted $HOME (literal text)", "%s '$HOME/%s' status" % (PY, REL), 2)
        add("refuse $HOMEX", '%s "$HOMEX/%s" status' % (PY, REL), 2)
        add("refuse ${HOMEX}", '%s "${HOMEX}/%s" status' % (PY, REL), 2)
        add("refuse $HOME followed by a name char", '%s "$HOME.x/%s" status' % (PY, REL), 2)
        add("refuse $HOME/.. escape to a path that resolves to the harness",
            '%s "$HOME/../evil/%s" status' % (PY, REL), 2)
        add("refuse $HOME in a later argument (quoted)", "%s %s status \"$HOME\"" % (PY, d), 2)
        add("refuse $HOME in a later argument (bare)", "%s %s note $HOME" % (PY, d), 2)
        add("refuse command substitution", "%s %s status $(touch pwned)" % (PY, d), 2)
        add("refuse command substitution inside quotes", '%s %s note "$(touch pwned)"' % (PY, d), 2)
        add("refuse backticks", "%s %s status `touch pwned`" % (PY, d), 2)
        add("refuse a trailing ; cmd", "%s %s status; touch pwned" % (PY, d), 2)
        add("refuse a trailing && cmd", "%s %s status && touch pwned" % (PY, d), 2)
        add("refuse a pipe", "%s %s status | tee pwned" % (PY, d), 2)
        add("refuse a different file under HOME", '%s "$HOME/.claude/skills/done-harness/scripts/other.py" status' % PY, 2)
        add("refuse a different directory", '%s "$HOME/.claude/skills/elsewhere/scripts/donectl.py" status' % PY, 2)
        add("refuse a non-python interpreter", 'sh %s status' % d, 2)
        add("refuse the path as an argument to another script", '%s /tmp/other.py %s status' % (PY, d), 2)
        add("refuse a code-bearing python option", '%s -c %s' % (PY, d), 2)
        add("refuse an option that swallows the path", '%s -W %s status' % (PY, d), 2)
        add("refuse $HOME as the interpreter", '$HOME/bin/python3 %s status' % d, 2)
        add("refuse a brace-expansion of HOME", '%s "${HOME:-/tmp}/%s" status' % (PY, REL), 2)
        # HOME points at a real COPY of donectl.py: not this file, so not admitted (judged by THIS checkout)
        add("refuse HOME pointing at a real copy of donectl.py", '%s "$HOME/%s" status' % (PY, REL), 2,
            h=copy_home, via="judge")
        add("control: the same command under the symlinked home is admitted", '%s "$HOME/%s" status' % (PY, REL), 0,
            h=home, via="judge")
        # HOME the shell cannot be trusted to share with this process. These two must be able to FAIL:
        # a relative HOME is run from `base`, where "home" really IS this checkout, so only the guard
        # (not the realpath compare) can refuse it; an unset HOME is asserted at the guard itself.
        add("refuse when HOME is relative (and would resolve to this checkout)",
            '%s "$HOME/%s" status' % (PY, REL), 2, h="home", via="judge_in_base")

        for label, command, want, h, via in cases:
            if via == "judge":
                got = judge(command, h)
                got = 0 if got == 0 else 2
            elif via == "judge_in_base":
                got = judge(command, h, cwd=base)
                got = 0 if got == 0 else 2
            else:
                got = hook_rc(command, repo, h)
            ok = got == want
            print("%s %s  (want rc %s, got %s)" % ("ok  " if ok else "FAIL", label, want, got))
            if not ok:
                failed += 1
                print("     command: %s" % command)
        for label, h, want in (("HOME unset", None, "None"), ("HOME relative", "home", "None"),
                               ("HOME absolute", home, repr(home))):
            got = home_for_token(h)
            ok = got == want
            print("%s home guard: %s -> %s  (want %s)" % ("ok  " if ok else "FAIL", label, got, want))
            failed += 0 if ok else 1
        # The two sources of "home" (the shell's HOME, expanduser's) agree on POSIX, so the check that
        # refuses when they differ (Windows prefers USERPROFILE) cannot fire there. Force a disagreement.
        code = ("import sys; sys.path.insert(0, %r); import donectl; "
                "donectl.os.path.expanduser = lambda p: '/somewhere/else'; "
                "print(repr(donectl._home_for_script_token()))" % HERE)
        got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             env=dict(os.environ, HOME=home, PYTHONDONTWRITEBYTECODE="1")).stdout.strip()
        ok = got == "None"
        print("%s home guard: expanduser and HOME disagree -> %s  (want None)" % ("ok  " if ok else "FAIL", got))
        failed += 0 if ok else 1
        if plain_base:
            shutil.rmtree(plain_base, ignore_errors=True)
        if os.path.exists(os.path.join(repo, "pwned")):
            failed += 1
            print("FAIL a refused command left a side effect")
    print("%s: %d failing" % ("FAILED" if failed else "PASSED", failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
