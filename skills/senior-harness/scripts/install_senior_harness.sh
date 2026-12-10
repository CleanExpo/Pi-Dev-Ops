#!/usr/bin/env bash
# Install one canonical Senior Harness control stack for all supported skill roots.
#
# The lifecycle hooks in .claude/settings.json and .codex/hooks.json execute the
# $HOME-installed copy of setup_driver.py, not the checkout. Without this install
# step those commands resolve to nothing and the harness never runs.
#
# Ownership (decided 28/11/2026): Pi-Dev-Ops owns senior-harness, model-router and
# unlazy. The setup receipt binds all three folders as one control stack, and the
# router it executes lives in this repository's app/server, so they are versioned
# together here and nowhere else. Every other repository must leave these slots
# alone. In particular the skills-library checkout at ~/.claude must ignore
# skills/senior-harness, skills/model-router and skills/unlazy (no trailing slash:
# Codex and Agents slots are symlinks; Claude's are local copies, RA-9087) and
# must not track copies of them. Otherwise a pull there could re-vendor,
# overwrite or delete what this installer places, so preflight
# refuses any slot that an enclosing Git checkout tracks or does not ignore.
#
# Live links (RA-8715): a link that resolves to another copy is in use, so it is only
# moved with --move-live-links, and never away from a Git checkout whose uncommitted
# work cannot be ruled out. Twice, a run from a second checkout silently took a fix
# out of use that existed only as uncommitted files in the linked copy.
set -euo pipefail

DRY_RUN=0
ENTRY_ONLY=0
MOVE_LIVE_LINKS=0
while (($#)); do
  case "$1" in
    --dry-run|-n) DRY_RUN=1 ;;
    --entry-only) ENTRY_ONLY=1 ;;
    --move-live-links) MOVE_LIVE_LINKS=1 ;;
    --help|-h)
      echo "Usage: install_senior_harness.sh [--dry-run] [--entry-only] [--move-live-links]"
      exit 0
      ;;
    *) echo "ERROR: unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

# cd -P resolves symlinked path components, so running the installed copy at
# $HOME/.claude/skills/senior-harness/scripts still finds the real checkout.
SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -P "$SCRIPT_DIR/../../.." && pwd)"
SOURCE_ROOT="$REPO_ROOT/skills"
SKILLS=(senior-harness model-router unlazy)
TARGET_ROOTS=("$HOME/.codex/skills" "$HOME/.claude/skills" "$HOME/.agents/skills")
ENTRY_SOURCE="$REPO_ROOT/scripts/pi-ceo-harness"
ENTRY_TARGET="$HOME/.local/bin/pi-ceo-harness"

for skill in "${SKILLS[@]}"; do
  [[ -f "$SOURCE_ROOT/$skill/SKILL.md" ]] || {
    echo "ERROR: required source skill is missing: $SOURCE_ROOT/$skill" >&2
    exit 2
  }
done
[[ -x "$ENTRY_SOURCE" ]] || {
  echo "ERROR: required entry launcher is missing or not executable: $ENTRY_SOURCE" >&2
  exit 2
}

# A slot inside a Git checkout belongs to that checkout unless the checkout
# ignores it. Git is asked from the nearest existing ancestor, so a checkout whose
# skills/ folder does not exist yet still counts. Fail closed: a tracked slot, an
# unignored slot, or Git being unavailable each refuse. A slot outside every
# checkout has no competing owner.
#
# Every ownership question is asked about the slot's own checkout and nothing else.
# Two inputs used to redirect it (CodeRabbit, PR 1039): inherited Git location
# variables (an exported GIT_DIR pointed every check at another repository), and a
# symlinked folder above the slot (the .git walk climbed the symlink's parents, not
# the real ones). So the variables are cleared for this script, and checkout_probe
# resolves the probe to its physical folder before Git or the walk sees it.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \
  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_PREFIX GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
  GIT_DISCOVERY_ACROSS_FILESYSTEM

checkout_probe() {
  # The nearest existing ancestor of a slot, as a physical path. Fails closed.
  local probe
  probe="$(dirname -- "$1")"
  while [[ ! -d "$probe" ]]; do probe="$(dirname -- "$probe")"; done
  (cd -P -- "$probe" && pwd -P) || {
    echo "ERROR: cannot resolve the folder above $1, so its ownership cannot be checked" >&2
    exit 3
  }
}

has_enclosing_git_marker() {
  local dir="$1"
  while :; do
    [[ -e "$dir/.git" ]] && return 0
    [[ "$dir" == "/" || -z "$dir" ]] && return 1
    dir="$(dirname -- "$dir")"
  done
}

refuse_checkout_owned_slot() {
  local target_path="$1" skill="$2" nearest probe relative top status=0
  nearest="$(dirname -- "$target_path")"
  while [[ ! -d "$nearest" ]]; do nearest="$(dirname -- "$nearest")"; done
  # Relative to the nearest existing folder, so a symlinked component above it
  # (macOS /var) cannot make Git read the slot as outside the checkout.
  relative="${target_path#"$nearest"/}"
  probe="$(checkout_probe "$target_path")"
  command -v git >/dev/null 2>&1 || {
    echo "ERROR: git is unavailable, so ownership of $target_path cannot be checked" >&2
    exit 3
  }
  top="$(git -C "$probe" rev-parse --show-toplevel 2>/dev/null)" || {
    # A failing rev-parse means "outside every checkout" only when no .git sits
    # above the slot. A .git that Git cannot inspect (dubious ownership, a broken
    # repository) must refuse, or the tracked and ignored checks are skipped.
    has_enclosing_git_marker "$probe" || return 0
    echo "ERROR: git could not inspect the checkout that contains $target_path, so its ownership cannot be checked" >&2
    echo "       (for example Git refuses a repository owned by another user without a safe.directory entry)." >&2
    exit 3
  }
  if git -C "$probe" ls-files --error-unmatch -- "$relative" >/dev/null 2>&1; then
    echo "ERROR: refusing to link $target_path: it is tracked by the git checkout at $top." >&2
    echo "       Pi-Dev-Ops owns $skill; that checkout must stop tracking and ignore it." >&2
    exit 3
  fi
  git -C "$probe" check-ignore -q -- "$relative" || status=$?
  if [[ $status -ne 0 ]]; then
    echo "ERROR: refusing to link $target_path: the git checkout at $top does not ignore it." >&2
    echo "       A later sync there could vendor or remove the link; ignore the slot first." >&2
    exit 3
  fi
}

physical_path() {
  # The physical path an existing link, file or folder resolves to.
  local path="$1" next
  if [[ -d "$path" ]]; then
    (cd -P -- "$path" && pwd -P)
    return
  fi
  while [[ -L "$path" ]]; do
    next="$(readlink "$path")" || return 1
    [[ "$next" == /* ]] || next="$(dirname -- "$path")/$next"
    path="$next"
  done
  next="$(cd -P -- "$(dirname -- "$path")" && pwd -P)" || return 1
  printf '%s/%s\n' "$next" "$(basename -- "$path")"
}

# A link that resolves to something other than its source is live: some session may be
# running that copy. Dead links and other spellings of the source have nothing to lose.
refuse_moving_live_link() {
  local link="$1" source="$2" current wanted folder top tracked changes ignored=0
  [[ -L "$link" && -e "$link" ]] || return 0
  current="$(physical_path "$link")" && wanted="$(physical_path "$source")" || {
    echo "ERROR: cannot resolve $link, so the copy it uses cannot be checked" >&2
    exit 3
  }
  [[ "$current" == "$wanted" ]] && return 0
  if [[ $MOVE_LIVE_LINKS -eq 0 ]]; then
    echo "ERROR: refusing to move the live link $link" >&2
    echo "       from $current" >&2
    echo "       to   $wanted" >&2
    echo "       Find out why it points there, then rerun with --move-live-links if it should move." >&2
    exit 3
  fi
  folder="$current"
  [[ -d "$folder" ]] || folder="$(dirname -- "$folder")"
  command -v git >/dev/null 2>&1 || {
    echo "ERROR: git is unavailable, so $current cannot be checked for uncommitted work" >&2
    exit 3
  }
  if ! top="$(git -C "$folder" rev-parse --show-toplevel 2>/dev/null)"; then
    has_enclosing_git_marker "$folder" || return 0
    echo "ERROR: git could not inspect the checkout that contains $current, so uncommitted work there cannot be ruled out" >&2
    exit 3
  fi
  # Git status says nothing about an ignored copy, so it cannot vouch for one.
  git -C "$folder" check-ignore -q -- "$current" || ignored=$?
  if [[ $ignored -ne 1 ]]; then
    echo "ERROR: refusing to move $link: git cannot vouch for $current (ignored by its checkout, or not inspectable)" >&2
    exit 3
  fi
  # Status never looks at a file flagged assume-unchanged (lower-case tag) or
  # skip-worktree (S), so an edit to one is invisible to it.
  tracked="$(git -C "$top" ls-files -v)" || {
    echo "ERROR: git could not list the checkout that contains $current" >&2
    exit 3
  }
  if LC_ALL=C grep -q '^[a-zS] ' <<<"$tracked"; then
    echo "ERROR: refusing to move $link: the checkout that contains $current hides files from git status (assume-unchanged or skip-worktree)" >&2
    exit 3
  fi
  # The whole checkout, not the skill folder: the control stack imports from outside it.
  changes="$(git --no-optional-locks -c core.fsmonitor=false -C "$folder" status --porcelain --untracked-files=all --ignore-submodules=none)" || {
    echo "ERROR: git could not read the status of the checkout that contains $current" >&2
    exit 3
  }
  if [[ -n "$changes" ]]; then
    echo "ERROR: refusing to move $link: the checkout that contains $current has uncommitted changes" >&2
    echo "       Commit them or move them aside first; --move-live-links does not override this." >&2
    exit 3
  fi
}

# Claude's three slots are real local COPIES, not links (RA-9087). The claude-stable
# startup check (~/.local/share/claude-stable/startup-preflight.py) refuses to launch Claude
# unless ~/.claude/skills/senior-harness is a local directory, and refuses any link under
# ~/.claude/skills that reaches an external volume, so an unmounted drive can never take
# the safeguard away. A copy works because run_setup_driver.sh finds the checkout that
# holds app/ (RA-9085), starting from the source named in the copy's marker. Codex and
# Agents slots stay links. live_sync.py refreshes the copies when it moves the live
# checkout; otherwise rerun this installer to refresh them.
COPY_ROOT="$HOME/.claude/skills"
COPY_MARKER=".pi-dev-ops-installed-copy"

is_copy_slot() { [[ "$(dirname -- "$1")" == "$COPY_ROOT" ]]; }

same_tree() {
  diff -rq -x __pycache__ -x .pytest_cache -x "$COPY_MARKER" -- "$1" "$2" >/dev/null 2>&1
}

# A real folder at the copy slot is replaced only when this installer made it (marker)
# or it already matches the source exactly. Anything else may hold someone's work.
refuse_unmanaged_copy() {
  local target_path="$1" source_path="$2"
  [[ -L "$target_path" || ! -e "$target_path" ]] && return 0
  if [[ -d "$target_path" ]] && { [[ -f "$target_path/$COPY_MARKER" ]] || same_tree "$target_path" "$source_path"; }; then
    return 0
  fi
  echo "ERROR: refusing to replace real path: $target_path" >&2
  echo "       It was not installed by this installer and differs from $source_path." >&2
  echo "       Move it aside, then rerun the installer." >&2
  exit 3
}

if [[ $ENTRY_ONLY -eq 1 ]]; then
  if [[ ! -L "$ENTRY_TARGET" && -e "$ENTRY_TARGET" ]]; then
    echo "ERROR: refusing to replace real path: $ENTRY_TARGET" >&2
    exit 3
  fi
  refuse_moving_live_link "$ENTRY_TARGET" "$ENTRY_SOURCE"
  if [[ $DRY_RUN -eq 1 ]]; then
    echo "ENTRY_ONLY $ENTRY_TARGET -> $ENTRY_SOURCE"
    exit 0
  fi
  mkdir -p -- "$(dirname "$ENTRY_TARGET")"
  ln -sfn -- "$ENTRY_SOURCE" "$ENTRY_TARGET"
  echo "Senior Harness entry launcher installed: $ENTRY_TARGET"
  exit 0
fi

# Preflight every destination before changing any of them. A protected real
# directory in the last slot must leave the earlier ones untouched too.
for target_root in "${TARGET_ROOTS[@]}"; do
  for skill in "${SKILLS[@]}"; do
    target_path="$target_root/$skill"
    refuse_checkout_owned_slot "$target_path" "$skill"
    if is_copy_slot "$target_path"; then
      refuse_unmanaged_copy "$target_path" "$SOURCE_ROOT/$skill"
      refuse_moving_live_link "$target_path" "$SOURCE_ROOT/$skill"
      continue
    fi
    if [[ ! -L "$target_path" && -e "$target_path" ]]; then
      echo "ERROR: refusing to replace real path: $target_path" >&2
      exit 3
    fi
    refuse_moving_live_link "$target_path" "$SOURCE_ROOT/$skill"
  done
done
if [[ ! -L "$ENTRY_TARGET" && -e "$ENTRY_TARGET" ]]; then
  echo "ERROR: refusing to replace real path: $ENTRY_TARGET" >&2
  exit 3
fi
refuse_moving_live_link "$ENTRY_TARGET" "$ENTRY_SOURCE"

# The real install is a small transaction. Every prior symlink is recorded and
# rolled back if a later mkdir/link fails, so a failure in the last root cannot
# leave the earlier roots pointing at a different control stack.
changed_paths=()
previous_targets=()
previous_states=()
created_roots=()
copy_backups=()
copy_stage=""
committed=0

install_copy() {
  local target_path="$1" source_path="$2" commit saved
  if [[ ! -L "$target_path" && -f "$target_path/$COPY_MARKER" ]] && same_tree "$target_path" "$source_path"; then
    echo "CURRENT $target_path"
    return 0
  fi
  echo "COPY    $target_path <- $source_path"
  [[ $DRY_RUN -eq 1 ]] && return 0
  copy_stage="$target_path.installing.$$"
  rm -rf -- "$copy_stage"
  mkdir -p -- "$copy_stage"
  cp -R -- "$source_path/." "$copy_stage/"
  find "$copy_stage" -type d \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
  commit="$(git -C "$source_path" rev-parse HEAD 2>/dev/null || echo unknown)"
  printf 'source=%s\ncommit=%s\n' "$source_path" "$commit" >"$copy_stage/$COPY_MARKER"
  if [[ -e "$target_path" || -L "$target_path" ]]; then
    saved="$target_path.previous.$$"
    mv -- "$target_path" "$saved"
    changed_paths+=("$target_path")
    previous_targets+=("$saved")
    previous_states+=(copy-saved)
    copy_backups+=("$saved")
  else
    changed_paths+=("$target_path")
    previous_targets+=("")
    previous_states+=(copy-missing)
  fi
  mv -- "$copy_stage" "$target_path"
  copy_stage=""
}
rollback() {
  local status=$?
  [[ "$committed" == 1 || "$DRY_RUN" == 1 ]] && return "$status"
  trap - ERR INT TERM
  local index target previous state
  for ((index=${#changed_paths[@]}-1; index>=0; index--)); do
    target="${changed_paths[index]}"
    previous="${previous_targets[index]}"
    state="${previous_states[index]}"
    if [[ "$state" == copy-missing ]]; then
      rm -rf -- "$target"
    elif [[ "$state" == copy-saved ]]; then
      rm -rf -- "$target"
      mv -- "$previous" "$target"
    elif [[ "$state" == missing ]]; then
      rm -f -- "$target"
    else
      ln -sfn -- "$previous" "$target"
    fi
  done
  [[ -n "$copy_stage" ]] && rm -rf -- "$copy_stage"
  for ((index=${#created_roots[@]}-1; index>=0; index--)); do
    rmdir -- "${created_roots[index]}" 2>/dev/null || true
  done
  echo "ERROR: install failed; previous skill links were restored" >&2
  return "$status"
}
trap rollback ERR INT TERM

if [[ $DRY_RUN -eq 0 ]]; then
  for target_root in "${TARGET_ROOTS[@]}"; do
    if [[ ! -d "$target_root" ]]; then
      mkdir -p -- "$target_root"
      created_roots+=("$target_root")
    fi
  done
  if [[ ! -d "$(dirname "$ENTRY_TARGET")" ]]; then
    mkdir -p -- "$(dirname "$ENTRY_TARGET")"
    created_roots+=("$(dirname "$ENTRY_TARGET")")
  fi
fi

for target_root in "${TARGET_ROOTS[@]}"; do
  for skill in "${SKILLS[@]}"; do
    source_path="$SOURCE_ROOT/$skill"
    target_path="$target_root/$skill"
    if is_copy_slot "$target_path"; then
      install_copy "$target_path" "$source_path"
      continue
    fi
    if [[ -L "$target_path" ]]; then
      if [[ "$(readlink "$target_path")" == "$source_path" ]]; then
        echo "CURRENT $target_path"
      else
        echo "UPDATE  $target_path -> $source_path"
        if [[ $DRY_RUN -eq 0 ]]; then
          changed_paths+=("$target_path")
          previous_targets+=("$(readlink "$target_path")")
          previous_states+=(present)
          ln -sfn -- "$source_path" "$target_path"
        fi
      fi
    else
      echo "LINK    $target_path -> $source_path"
      if [[ $DRY_RUN -eq 0 ]]; then
        changed_paths+=("$target_path")
        previous_targets+=("")
        previous_states+=(missing)
        ln -s -- "$source_path" "$target_path"
      fi
    fi
  done
done

if [[ -L "$ENTRY_TARGET" ]]; then
  if [[ "$(readlink "$ENTRY_TARGET")" == "$ENTRY_SOURCE" ]]; then
    echo "CURRENT $ENTRY_TARGET"
  else
    echo "UPDATE  $ENTRY_TARGET -> $ENTRY_SOURCE"
    if [[ $DRY_RUN -eq 0 ]]; then
      changed_paths+=("$ENTRY_TARGET")
      previous_targets+=("$(readlink "$ENTRY_TARGET")")
      previous_states+=(present)
      ln -sfn -- "$ENTRY_SOURCE" "$ENTRY_TARGET"
    fi
  fi
else
  echo "LINK    $ENTRY_TARGET -> $ENTRY_SOURCE"
  if [[ $DRY_RUN -eq 0 ]]; then
    changed_paths+=("$ENTRY_TARGET")
    previous_targets+=("")
    previous_states+=(missing)
    ln -s -- "$ENTRY_SOURCE" "$ENTRY_TARGET"
  fi
fi

committed=1
trap - ERR INT TERM
for saved in "${copy_backups[@]+"${copy_backups[@]}"}"; do rm -rf -- "$saved"; done
echo "Senior Harness control stack is aligned across Codex, Claude, and Agents skill discovery."
