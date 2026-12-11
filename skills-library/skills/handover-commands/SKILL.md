---
name: handover-commands
description: Use before handing Phill any command to run himself (a terminal line, a script, a git or gh step), and when editing the machine table. Checks the command names its machine, uses absolute paths, carries a host guard and points at paths that exist there.
---

# Handover commands

Phill runs handed-over commands on the Mac Mini (user `phill-mac`) while the folders usually live on the MacBook (user `phillmcgurk`). A `~` path or an unguarded command fails there.

Before handing over any command:

```
python3 skills/handover-commands/scripts/check_handover_cmd.py --machine <macbook|mini> --file <cmd-file> --probe
```

Hand it over only when it prints `OK`. Exit 1 means fix what it names; exit 3 means the machine could not be asked (UNKNOWN, not a pass): say so and hand over nothing unchecked. One checked command per step, in plain words, for the machine it names.

Generate the command, never hand-write it: `python3 skills/handover-commands/scripts/check_handover_cmd.py --machine <macbook|mini> --render <template> slot=value ...` prints the exact guarded command (templates in `templates.json`, for example `git-status repo=/Users/phillmcgurk/Pi-Dev-Ops`). The checker accepts only a guard plus steps that equal a template with its slots filled; it does not read options or flags, so anything not in a template is refused. A path with spaces (for example `/Volumes/MacBook SSD EXT/...`) is rendered single-quoted, and only that exact form is accepted. Need a new form? Add a template and a line to `references/good-commands.txt`. Multi-step work goes in a script file, handed over through the `merge-ready` style `python3 <script>` template only if a template exists.

What this check is not: it does not decide whether a command is safe. The allowed templates can still run code from repository config, hooks, aliases or merge drivers. That is a named limit (L1), not a finding; see `references/accepted-forms.md`.

The machines (hostname, user, home, ssh alias) are in `machines.json`, the one table. `fleet-compute` keeps its own homes and a test keeps them equal to it. Tests: `python3 skills/handover-commands/scripts/test_check_handover_cmd.py`. Lessons: `rules/lessons.md` (K-A).
