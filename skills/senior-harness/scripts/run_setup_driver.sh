#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
repo_python="$script_dir/../../../.venv/bin/python"
python_bin=${SENIOR_HARNESS_PYTHON:-}

# A UserPromptSubmit or SessionStart hook that cannot run at all (no interpreter,
# missing import, crash) warns and lets the prompt through. PreToolUse still fails
# closed, so a broken harness can never let an edit, push or deploy past it
# (RA-9085). A deliberate denial from a working driver blocks on every event.
is_advisory_hook() {
  while [ "$#" -gt 0 ]; do
    if [ "$1" = "--event" ]; then
      case "${2:-}" in UserPromptSubmit|SessionStart) return 0 ;; esac
      return 1
    fi
    shift
  done
  return 1
}

is_compatible_python() {
  [ -n "$1" ] && [ -x "$1" ] &&
    [ "$("$1" -c 'import sys; print("senior-harness-python-ok" if sys.version_info >= (3, 10) else "")' 2>/dev/null || true)" = "senior-harness-python-ok" ]
}

if is_compatible_python "$python_bin"; then
  selected_python=$python_bin
elif is_compatible_python "$repo_python"; then
  selected_python=$repo_python
elif command -v python3 >/dev/null 2>&1 && is_compatible_python "$(command -v python3)"; then
  selected_python=$(command -v python3)
else
  # Bare `python3` is often the OS's own interpreter (macOS: /usr/bin/python3 = 3.9)
  # while newer releases are installed only under versioned names. Probe those,
  # newest first, before failing closed. tests/test_senior_harness_launcher_python.py
  # guards this branch.
  selected_python=
  for candidate in python3.14 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$candidate" >/dev/null 2>&1 && is_compatible_python "$(command -v "$candidate")"; then
      selected_python=$(command -v "$candidate")
      break
    fi
  done
fi

reason="Senior Harness denied execution: Python 3.10 or newer is unavailable. Set SENIOR_HARNESS_PYTHON to a compatible interpreter."
if [ -z "$selected_python" ]; then
  printf '%s\n' "$reason" >&2
  # Prompt-level hooks warn and let the prompt through; tool use stays blocked
  # (RA-9085). See is_advisory_hook below.
  if [ "${1:-}" = "hook" ] && is_advisory_hook "$@"; then
    printf '%s\n' "Senior Harness: prompt allowed, but tool use stays blocked until this is fixed." >&2
    exit 1
  fi
  exit 2
fi

# The driver imports `app.server.*` from the Pi-Dev-Ops checkout. A symlinked
# install reaches it through `cd -P` above; a plain copy (for example under
# ~/.claude/skills or a plugin's skills-library) does not, and every hook then
# died with ModuleNotFoundError: No module named 'app' (RA-9085). Find the
# checkout and put it on PYTHONPATH: walk up from the real script location, then
# from the source an installed copy records (RA-9087), then SENIOR_HARNESS_REPO,
# the canonical checkout and the plugin copy.
has_app() { [ -n "$1" ] && [ -f "$1/app/server/task_routing.py" ]; }
app_root=
copy_source=
marker="$script_dir/../.pi-dev-ops-installed-copy"
if [ -f "$marker" ]; then
  copy_source=$(sed -n 's/^source=//p' "$marker" | head -n 1)
fi
for start in "$script_dir" "$copy_source"; do
  [ -n "$start" ] || continue
  walk=$start
  while [ "$walk" != "/" ] && [ -n "$walk" ] && [ "$walk" != "." ]; do
    if has_app "$walk"; then app_root=$walk; break; fi
    walk=$(dirname -- "$walk")
  done
  [ -n "$app_root" ] && break
done
if [ -z "$app_root" ]; then
  for root_option in "${SENIOR_HARNESS_REPO:-}" "${HOME:-}/Pi-Dev-Ops" \
    "${HOME:-}/.claude/plugins/marketplaces/pi-dev-ops-mods"; do
    if has_app "$root_option"; then app_root=$root_option; break; fi
  done
fi
if [ -n "$app_root" ]; then
  PYTHONPATH="$app_root${PYTHONPATH:+:$PYTHONPATH}"
  export PYTHONPATH
fi

if [ "${1:-}" = "contract" ]; then
  shift
  exec "$selected_python" "$script_dir/senior_harness.py" "$@"
fi

if [ "${1:-}" = "hook" ]; then
  exec "$selected_python" "$script_dir/setup_hook_bootstrap.py" \
    "$script_dir/setup_driver.py" "$@"
fi

exec "$selected_python" "$script_dir/setup_driver.py" "$@"
