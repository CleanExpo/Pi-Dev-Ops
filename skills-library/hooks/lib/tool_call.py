"""What a tool call does, read from the call and never from its server's name (UNI-3634).

A guard that was chosen by a list of tool names left every unlisted door open: a connector named
by an id, and every shell that is not called Bash or PowerShell. So the two gates that stop writes
ask this file instead, and both installers register MATCHER.

MATCHER names only the tools that cannot run a command or call a service. Every other tool, and
every tool added later, goes through the gates. The named ones stay out so that a broken gate can
still be read and repaired.
"""
from __future__ import annotations

import re
import shlex

QUIET_TOOLS = ("Read", "Edit", "Write", "NotebookEdit", "Glob", "Grep")
# Claude Code reads a matcher with any other character in it as an unanchored JavaScript pattern
# (code.claude.com/docs/en/hooks, read 30/11/2026), so both ends are anchored here.
MATCHER = "^(?!(?:" + "|".join(QUIET_TOOLS) + ")$)"
# What the installers registered before. MATCHER covers each of these.
RETIRED_SHELLS = ("Bash", "PowerShell")
RETIRED_SUPABASE = "mcp__.*[Ss]upabase.*"

COMMAND_KEYS = ("command", "cmd")
# Where a call keeps the rest of its command's words: {"command": "npm", "args": ["run", "dev"]}.
ARGUMENT_KEYS = ("args", "argv", "arguments")
FOLDER_KEYS = ("cwd", "workdir", "work_dir", "working_dir", "working_directory")
SERVICES = ("github", "gitlab", "bitbucket", "supabase")


def spell(name: str) -> str:
    """One spelling for a name: `apply-migration` and `applyMigration` are apply_migration."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return name.replace("-", "_").lower()


class Call:
    """One tool call. A gate reads it through here and never from the raw input, because an input
    may be spelled in several ways and may be given more than once. `values` returns them all, so a
    harmless one cannot hide the other."""

    def __init__(self, payload: dict) -> None:
        self.tool = str(payload.get("tool_name") or payload.get("tool") or "")
        action = spell(self.tool.rsplit("__", 1)[-1].rsplit(".", 1)[-1])
        # One server for many services puts the service in front: codex_apps' github_fetch_file.
        first, _, rest = action.partition("_")
        self.action = rest if rest and first in SERVICES else action
        self.has_input = isinstance(payload.get("tool_input"), dict)
        self._given: dict = payload["tool_input"] if self.has_input else {}
        self._folder = payload.get("cwd")

    def items(self) -> list[tuple[str, object]]:
        """Every input, under its one spelling."""
        return [(spell(str(key)), value) for key, value in self._given.items()]

    def values(self, *names: str) -> list:
        """The value of every input that has one of these names, in any spelling."""
        return [value for name, value in self.items() if name in names]

    def commands(self) -> list[str]:
        """Every shell command the call carries. Each must be judged."""
        found = []
        for value in filter(None, map(_text, self.values(*COMMAND_KEYS))):
            found.append(value)
            found += [f"{value} {more}" for more in map(_text, self.values(*ARGUMENT_KEYS)) if more]
        return list(dict.fromkeys(found))


    def folder(self) -> str | None:
        """The folder the command runs in. Two different ones are refused: which the tool uses is
        not known, and the folder decides whose receipt is read."""
        named = list(dict.fromkeys(str(value) for value in self.values(*FOLDER_KEYS) if value))
        if len(named) > 1:
            raise ValueError("the call names two folders: " + " and ".join(named))
        return named[0] if named else (str(self._folder) if self._folder else None)


def _text(value: object) -> str:
    if isinstance(value, list) and all(isinstance(word, str) for word in value):
        value = shlex.join(value)
    return value if isinstance(value, str) and value.strip() else ""
