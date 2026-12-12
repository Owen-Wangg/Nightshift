#!/usr/bin/env bash
# Run every project check in parallel. One output file per step, one summary
# line per step, the tail of each failed step, non-zero exit if any failed.
# Steps whose inputs did not change are skipped (and listed). Changed paths come
# from git diff against the merge base with upstream/main (then origin/main).
# --all, CI=true or KR_CHECK_ALL=1 runs every step in full; so does no merge base.
# Every step starts at once and the results print in step order (lint first).
# A docs-only diff (every changed path under docs/ or *.md) skips pytest-default.
# Tuning: KR_CHECK_NDEFAULT / KR_CHECK_N310 set the pytest -n values and KR_GUARD_TEST_JOBS
# the guard workers (default: the cores split 3 / 3 / 2 of 8 so the runs do not oversubscribe).
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2
OUT="$(mktemp -d "${TMPDIR:-/tmp}/kr-check.XXXXXX")"
TAIL_LINES="${KR_CHECK_TAIL:-30}"

RUN_ALL=0
for a in "$@"; do [ "$a" = "--all" ] && RUN_ALL=1; done
[ "${CI:-}" = "true" ] && RUN_ALL=1
[ "${KR_CHECK_ALL:-}" = "1" ] && RUN_ALL=1

CORES="$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 4)"

# Changed paths: committed since the merge base plus working tree and untracked.
CHANGED=""
if [ "$RUN_ALL" -eq 0 ]; then
  BASE=""
  for ref in upstream/main origin/main; do
    BASE="$(git merge-base HEAD "$ref" 2>/dev/null)" && [ -n "$BASE" ] && break
    BASE=""
  done
  if [ -n "$BASE" ]; then
    CHANGED="$( { git diff --name-only "$BASE"; git ls-files -o --exclude-standard; } 2>/dev/null | sort -u)"
  else
    RUN_ALL=1
    echo "check: no merge base with upstream/main or origin/main, running every step"
  fi
fi

# changed REGEX: true when a changed path matches (always true with RUN_ALL).
changed() { [ "$RUN_ALL" -eq 1 ] || printf '%s\n' "$CHANGED" | grep -Eq "$1"; }

STEPS=()
SKIPPED=()
PY310_FILES=()
add_step() { STEPS+=("$1"); }
skip_step() { SKIPPED+=("$1: $2"); }

# Docs-only diff: nothing changed that the default test suite reads.
DOCS_ONLY=0
if [ "$RUN_ALL" -eq 0 ] && [ -n "$CHANGED" ] && ! printf '%s\n' "$CHANGED" | grep -Evq '^docs/|\.md$'; then
  DOCS_ONLY=1
fi

if [ "$DOCS_ONLY" -eq 1 ]; then
  skip_step pytest-default "docs-only change (--all runs it)"
else
  add_step pytest-default
fi

if changed '^kr/(tests/(conftest\.py|__init__\.py)|pyproject\.toml|uv\.lock)$'; then
  add_step pytest-py310
else
  while IFS= read -r f; do
    case "$f" in kr/tests/test_*.py) [ -f "$f" ] && PY310_FILES+=("${f#kr/}") ;; esac
  done <<<"$CHANGED"
  if [ "${#PY310_FILES[@]}" -gt 0 ]; then
    add_step pytest-py310
  else
    skip_step pytest-py310 "no kr/tests/test_*.py changed (--all runs the full 3.10 suite)"
  fi
fi

if changed '^(kr/src/|kiro/|ci/)'; then add_step bandit; else skip_step bandit "no file under kr/src, kiro or ci changed"; fi
if changed '^(kiro/guard/|kiro/run\.sh$)'; then add_step test-guard; else skip_step test-guard "no file under kiro/guard changed"; fi
if changed '^(kr/src/kiro_remote/templates/|ci/)'; then add_step cfn-lint; else skip_step cfn-lint "no CloudFormation template changed"; fi
add_step ruff-kr
add_step ruff-kiro
if changed '^kiro/(run\.sh|git-credential-tokenvault|guard/hooks/run-guard\.sh|guard/test-guard\.sh)$'; then add_step shellcheck; else skip_step shellcheck "none of the checked shell scripts changed"; fi

# Split the cores by measured cpu cost: the default run, the 3.10 run and the guard test cost about
# 150, 150 and 105 cpu-s, so with all three running the workers are 3 / 3 / 2 on 8 cores and they
# finish together. A pytest run that is alone gets every core.
HAVE_DEFAULT=0; HAVE_310=0; HAVE_GUARD=0
case " ${STEPS[*]} " in *" pytest-default "*) HAVE_DEFAULT=1 ;; esac
case " ${STEPS[*]} " in *" pytest-py310 "*) HAVE_310=1 ;; esac
case " ${STEPS[*]} " in *" test-guard "*) HAVE_GUARD=1 ;; esac
GUARD_DEF=$CORES
N310_DEF=$CORES
if [ "$HAVE_GUARD" -eq 1 ] && [ $(( HAVE_DEFAULT + HAVE_310 )) -gt 0 ]; then GUARD_DEF=$(( CORES / 4 )); fi
[ "$GUARD_DEF" -lt 1 ] && GUARD_DEF=1
if [ "$HAVE_310" -eq 1 ] && [ "$HAVE_DEFAULT" -eq 1 ]; then N310_DEF=$(( CORES * 3 / 8 ));
elif [ "$HAVE_310" -eq 1 ] && [ "$HAVE_GUARD" -eq 1 ]; then N310_DEF=$(( CORES - GUARD_DEF )); fi
[ "$N310_DEF" -lt 1 ] && N310_DEF=1
if [ "${#PY310_FILES[@]}" -gt 0 ] && [ "$N310_DEF" -gt "${#PY310_FILES[@]}" ]; then N310_DEF="${#PY310_FILES[@]}"; fi
ND_DEF=$CORES
if [ "$HAVE_310" -eq 1 ]; then ND_DEF=$(( CORES - N310_DEF )); if [ "$HAVE_GUARD" -eq 1 ]; then ND_DEF=$(( ND_DEF - GUARD_DEF )); fi
elif [ "$HAVE_GUARD" -eq 1 ]; then ND_DEF=$(( CORES - GUARD_DEF )); fi
[ "$ND_DEF" -lt 1 ] && ND_DEF=1
NDEFAULT="${KR_CHECK_NDEFAULT:-$ND_DEF}"
N310="${KR_CHECK_N310:-$N310_DEF}"
[ "$N310" -lt 1 ] && N310=1
GUARD_JOBS="${KR_GUARD_TEST_JOBS:-$GUARD_DEF}"

cmd_pytest-default() { (cd kr && env -u KR_BUCKET -u KR_DEVELOPER uv run --frozen pytest -q -n "$NDEFAULT"); }
# Own virtualenv so the two pytest runs do not rebuild each other's environment.
cmd_pytest-py310() { (cd kr && env -u KR_BUCKET -u KR_DEVELOPER UV_PROJECT_ENVIRONMENT="$ROOT/kr/.venv-py310" uv run --frozen --python 3.10 pytest -q -n "$N310" ${PY310_FILES[@]+"${PY310_FILES[@]}"}); }
cmd_ruff-kr() { (cd kr && uv run --frozen ruff check .); }
cmd_ruff-kiro() { (cd kr && uv run --frozen ruff check --config ../kiro/ruff.toml ../kiro/kr-remote ../kiro/healthcheck.py ../kiro/guard/hooks/guard.py); }
cmd_cfn-lint() { uv run --frozen --project ci cfn-lint kr/src/kiro_remote/templates/*.yaml; }
cmd_bandit() { uv run --frozen --project ci bandit -q -r kr/src kiro kiro/kr-remote -ll; }
cmd_test-guard() { KR_GUARD_TEST_JOBS="$GUARD_JOBS" bash kiro/guard/test-guard.sh; }
cmd_shellcheck() { uvx --from shellcheck-py shellcheck kiro/run.sh kiro/git-credential-tokenvault kiro/guard/hooks/run-guard.sh kiro/guard/test-guard.sh; }

run_step() {
  local name="$1" start
  start=$(date +%s.%N)
  "cmd_$name" >"$OUT/$name.log" 2>&1
  local rc=$?
  printf '%s %s %s\n' "$rc" "$(awk -v a="$start" -v b="$(date +%s.%N)" 'BEGIN{printf "%.1f", b-a}')" "$name" >"$OUT/$name.res"
}

total_start=$(date +%s)
for sk in ${SKIPPED[@]+"${SKIPPED[@]}"}; do printf 'skipped %s\n' "$sk"; done
# One phase: lint, both pytest runs and the guard test start together (lint is short and light, so
# starting it first only left cores idle). Results print in step order afterwards.
for s in "${STEPS[@]}"; do
  run_step "$s" &
done
wait

failed=0
for s in "${STEPS[@]}"; do
  read -r rc secs _ <"$OUT/$s.res" || { rc=1; secs=0; }
  if [ "$rc" -eq 0 ]; then
    printf '%-14s %6ss  pass\n' "$s" "$secs"
  else
    printf '%-14s %6ss  FAIL (exit %s)\n' "$s" "$secs" "$rc"
    failed=1
  fi
done
for s in "${STEPS[@]}"; do
  read -r rc _ <"$OUT/$s.res" || rc=1
  if [ "$rc" -ne 0 ]; then
    printf '\n--- %s: last %s lines of %s ---\n' "$s" "$TAIL_LINES" "$OUT/$s.log"
    tail -n "$TAIL_LINES" "$OUT/$s.log"
  fi
done
printf '\ntotal %ss, step output in %s\n' "$(( $(date +%s) - total_start ))" "$OUT"
exit "$failed"
