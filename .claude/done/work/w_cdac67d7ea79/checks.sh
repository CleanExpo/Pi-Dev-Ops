#!/bin/bash
# Done checks for RA-8885. Usage: checks.sh new|mesh|red|gates|scope
set -u
W="$(pwd)"
SCRATCH="/Volumes/Mini Mini 2T Storage/hot/tmp/claude-501/s/489216623709/scratchpad"

fail() { echo "FAIL: $*"; exit 1; }

PY="$W/.venv/bin/python"
[ -x "$PY" ] || PY="/Users/phill-mac/Pi-Dev-Ops/.venv/bin/python"
[ -x "$PY" ] || PY="python3"

base="$(mktemp -d "$SCRATCH/ra8885-pdo.XXXXXX")" || fail "mktemp"
mkdir "$base/ws" "$base/src"
export SCAN_WORKSPACE_ROOT="$base/ws"

mb="$(git merge-base origin/main HEAD)" || fail "merge-base"
changed() { git diff --name-only origin/main...HEAD; }
new_tests() { changed | grep -E '^tests/test_mesh_run_folder[^/]*\.py$'; }
list_new() { files=(); while IFS= read -r f; do files+=("$f"); done < <(new_tests); [ ${#files[@]} -gt 0 ] || fail "no run-folder test file in the diff"; }

case "${1:-}" in
  new)
    list_new
    "$PY" -m pytest -q -p no:cacheprovider "${files[@]}" || fail "new tests" ;;
  mesh)
    "$PY" -m pytest -q -p no:cacheprovider tests/test_mesh_*.py tests/test_w1b_mesh_go.py tests/test_hermes_gateway_mesh_visibility.py || fail "mesh tests" ;;
  red)
    list_new
    git archive "$mb" | tar -x -C "$base/src" || fail "export of base"
    changed | grep -E '^tests/' | while IFS= read -r f; do
      [ -f "$f" ] || continue
      mkdir -p "$base/src/$(dirname "$f")"; cp "$f" "$base/src/$f"
    done
    ( cd "$base/src" && "$PY" -m pytest -q -p no:cacheprovider "${files[@]}" )
    rc=$?
    [ $rc -eq 1 ] || fail "expected test failures (exit 1) on the base code, got $rc"
    echo "PASS: red on base code" ;;
  gates)
    "$PY" .github/scripts/file_length_lint.py || fail "file length"
    "$PY" .github/scripts/function_length_lint.py || fail "function length"
    BASELINE_BASE_SHA="$mb" "$PY" .github/scripts/baseline_ratchet.py || fail "baseline ratchet"
    "$PY" .github/scripts/gate_parity_lint.py || fail "gate parity"
    "$PY" .github/scripts/proxy_fallback_lint.py || fail "proxy fallback"
    "$PY" scripts/check_frozen_paths.py --verify-manifest --min-files 91 || fail "frozen manifest"
    "$PY" scripts/check_frozen_paths.py --base "$mb" --head HEAD || fail "frozen paths"
    "$PY" scripts/secrets_check.py --repo-root . || fail "secrets scan"
    "$PY" -m ruff check app/ mesh/ || fail "ruff" ;;
  scope)
    [ -n "$(changed)" ] || fail "nothing changed"
    other="$(changed | grep -v -E '^(mesh|tests|app)/')"
    [ -z "$other" ] || fail "files outside mesh/, tests/, app/: $other"
    list_new
    changed ;;
  *) fail "unknown check" ;;
esac
echo "PASS: $1"
