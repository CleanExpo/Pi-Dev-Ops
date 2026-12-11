#!/usr/bin/env python3
"""No denied Codex skill may be left by install-gstack.sh (UNI-3639).

gstack's setup LINKS each skill on macOS and Linux and COPIES it on Windows. The prune removed links
only, so on the Windows PC all five denied skills stayed: skills that merge, deploy, copy browser
cookies, pair a remote agent and upgrade past the pin.

Fast and offline: a small stand-in for gstack at a commit of its own, and a copy of the installer
with its PIN set to that commit. The installer's logic is the real one.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.join(HERE, "install-gstack.sh")
ALLOW = os.path.join(HERE, "..", "allowlist.txt")

# What upstream's setup does, in the two ways it does it. $HOW is set by the test.
SETUP = r"""#!/usr/bin/env bash
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ "$2" = claude ]; then
  while read -r n; do
    mkdir -p "$HOME/.claude/skills/$n"; echo x > "$HOME/.claude/skills/$n/.gstack-owned"
  done < "$HERE/claude.txt"
  exit 0
fi
out="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$out"
for d in "$HERE"/.agents/skills/gstack-*; do
  t="$out/$(basename "$d")"
  if [ -d "$t" ] && [ ! -L "$t" ] && ! grep -q 'AUTO-GENERATED' "$t/SKILL.md"; then continue; fi
  rm -rf "$t"
  if [ "$HOW" = copy ]; then cp -R "$d" "$t"; else ln -s "$d" "$t"; fi
done
"""
CONFIG = r"""#!/usr/bin/env bash
mkdir -p "$HOME/.gstack"
printf '%s: %s\n' "$2" "$3" >> "$HOME/.gstack/config.yaml"
"""


def bash():
    """`bash`, and on Windows Git's own, never WSL's."""
    if os.name != "nt":
        return shutil.which("bash")
    folder = os.path.dirname(os.path.abspath(shutil.which("git")))
    # bin/ beside cmd/ is Git's own root. ucrt64/bin also holds a git.exe, and no shell that works.
    while not (os.path.isfile(os.path.join(folder, "bin", "bash.exe")) and
               os.path.isfile(os.path.join(folder, "cmd", "git.exe"))):
        assert folder != os.path.dirname(folder), "no Git for Windows around git.exe"
        folder = os.path.dirname(folder)
    return os.path.join(folder, "bin", "bash.exe")


def denied():
    with open(INSTALLER, encoding="utf-8") as f:
        return re.search(r'^CODEX_DENY="([^"]+)"', f.read(), re.M).group(1).split()


def put(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="\n", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)


class DeniedCodexSkills(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "home")
        self.skills = os.path.join(self.home, ".codex", "skills")
        src = os.path.join(self.tmp, "src")
        with open(ALLOW, encoding="utf-8") as f:
            allowed = [x for x in f.read().split("\n") if x and not x.startswith("#")]
        put(os.path.join(src, "setup"), SETUP, 0o755)
        put(os.path.join(src, "claude.txt"), "\n".join(allowed) + "\n")
        put(os.path.join(src, "bin", "gstack-config"), CONFIG, 0o755)
        for n in denied() + ["gstack-qa"]:
            put(os.path.join(src, ".agents", "skills", n, "SKILL.md"),
                "---\nname: %s\n---\n<!-- AUTO-GENERATED from SKILL.md.tmpl -->\n" % n)
            put(os.path.join(src, ".agents", "skills", n, "agents", "a.yaml"), "x: %s\n" % n)
        self.env = dict(os.environ, HOME=self.home, USERPROFILE=self.home, GIT_CONFIG_NOSYSTEM="1",
                        CODEX_HOME=os.path.join(self.home, ".codex"), GSTACK_SRC=src.replace("\\", "/"),
                        GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"))
        put(self.env["GIT_CONFIG_GLOBAL"], "[user]\n\tname = t\n\temail = t@example.invalid\n")
        for tool in ("bun", "codex"):
            put(os.path.join(self.tmp, "bin", tool), "#!/bin/sh\nexit 0\n", 0o755)
        self.env["PATH"] = os.path.join(self.tmp, "bin") + os.pathsep + self.env["PATH"]
        os.makedirs(os.path.join(self.home, ".claude", "skills"))
        self.git("init", "-q", "-b", "main", cwd=src)
        self.git("add", "-A", "-f", cwd=src)
        self.git("update-index", "--chmod=+x", "setup", "bin/gstack-config", cwd=src)
        self.git("commit", "-q", "-m", "seed", cwd=src)
        self.git("clone", "-q", "--bare", src, os.path.join(self.tmp, "origin.git"), cwd=self.tmp)
        self.git("remote", "add", "origin", os.path.join(self.tmp, "origin.git"), cwd=src)
        pin = self.git("rev-parse", "HEAD", cwd=src).strip()
        with open(INSTALLER, encoding="utf-8") as f:
            text, n = re.subn(r'^PIN="[0-9a-f]{40}"', 'PIN="%s"' % pin, f.read(), flags=re.M)
        self.assertEqual(n, 1)
        self.installer = os.path.join(self.tmp, "skill", "install", "install-gstack.sh")
        put(self.installer, text, 0o755)
        shutil.copyfile(ALLOW, os.path.join(self.tmp, "skill", "allowlist.txt"))

    def git(self, *args, cwd):
        r = subprocess.run(["git", *args], cwd=cwd, env=self.env, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 0, r.stdout)
        return r.stdout

    def install(self, how, **env):
        # To a file, so the timeout works on Windows too: see tests/test_bootstrap.py.
        with tempfile.TemporaryFile() as f:
            r = subprocess.run([bash(), self.installer.replace("\\", "/")], cwd=self.tmp,
                               env=dict(self.env, HOW=how, **env), stdin=subprocess.DEVNULL,
                               stdout=f, stderr=subprocess.STDOUT, timeout=120)
            f.seek(0)
            return r.returncode, f.read().decode("utf-8", "replace")

    def left(self):
        return sorted(n for n in denied() if os.path.lexists(os.path.join(self.skills, n)))

    def test_denied_copies_are_removed(self):
        code, out = self.install("copy")
        self.assertTrue(os.path.isdir(os.path.join(self.skills, "gstack-qa")), out)
        self.assertEqual(self.left(), [], out)
        self.assertEqual(code, 0, out)
        self.assertIn("gstack OK", out)

    def test_denied_copies_are_removed_on_every_run(self):
        self.install("copy")
        code, out = self.install("copy")
        self.assertEqual((self.left(), code), ([], 0), out)

    @unittest.skipIf(os.name == "nt", "Git Bash copies when asked for a link")
    def test_denied_links_are_removed(self):
        code, out = self.install("link")
        self.assertTrue(os.path.islink(os.path.join(self.skills, "gstack-qa")), out)
        self.assertEqual((self.left(), code), ([], 0), out)

    def test_a_folder_that_is_not_gstacks_is_kept_and_reported(self):
        own = os.path.join(self.skills, "gstack-upgrade", "SKILL.md")
        put(own, "my own notes\n")
        code, out = self.install("copy")
        self.assertEqual(self.left(), ["gstack-upgrade"], out)
        with open(own) as f:
            self.assertEqual(f.read(), "my own notes\n")
        self.assertNotEqual(code, 0, out)
        self.assertIn("denied Codex skill present: gstack-upgrade", out)

    def test_a_copy_with_a_file_of_the_persons_own_is_kept_and_reported(self):
        # Without codex on PATH setup does not refresh the copies, so one may hold added files.
        src = os.path.join(self.tmp, "src", ".agents", "skills", "gstack-upgrade")
        shutil.copytree(src, os.path.join(self.skills, "gstack-upgrade"))
        put(os.path.join(self.skills, "gstack-upgrade", "mine.md"), "mine\n")
        with open(self.installer, encoding="utf-8") as f:
            text = f.read().replace("command -v codex", "command -v no-codex-here")
        put(self.installer, text, 0o755)
        code, out = self.install("copy")
        self.assertTrue(os.path.isfile(os.path.join(self.skills, "gstack-upgrade", "mine.md")), out)
        self.assertNotEqual(code, 0, out)

    def test_no_comparison_source_means_nothing_is_removed(self):
        # diff against a folder that is not there must never read as "identical".
        put(os.path.join(self.skills, "gstack-upgrade", "SKILL.md"), "<!-- AUTO-GENERATED -->\n")
        shutil.rmtree(os.path.join(self.tmp, "src", ".agents"))
        with open(self.installer, encoding="utf-8") as f:
            text = f.read().replace('git -C "$SRC" checkout -q -f "$PIN"', ":").replace(
                "command -v codex", "command -v no-codex-here")
        put(self.installer, text, 0o755)
        code, out = self.install("copy")
        self.assertEqual(self.left(), ["gstack-upgrade"], out)
        self.assertNotEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
