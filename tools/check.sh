#!/usr/bin/env bash
# Run every project check in parallel. One output file per step, one summary
# line per step, the tail of each failed step, non-zero exit if any failed.
# Tuning: KR_CHECK_NDEFAULT / KR_CHECK_N310 set the pytest -n values (default 5 / 3).
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2
OUT="$(mktemp -d "${TMPDIR:-/tmp}/kr-check.XXXXXX")"
NDEFAULT="${KR_CHECK_NDEFAULT:-5}"
N310="${KR_CHECK_N310:-3}"
TAIL_LINES="${KR_CHECK_TAIL:-30}"

STEPS=(
  pytest-default
  pytest-py310
  ruff-kr
  ruff-kiro
  cfn-lint
  bandit
  test-guard
  shellcheck
)

cmd_pytest-default() { (cd kr && env -u KR_BUCKET -u KR_DEVELOPER uv run --frozen pytest -q -n "$NDEFAULT"); }
# Own virtualenv so the two pytest runs do not rebuild each other's environment.
cmd_pytest-py310() { (cd kr && env -u KR_BUCKET -u KR_DEVELOPER UV_PROJECT_ENVIRONMENT="$ROOT/kr/.venv-py310" uv run --frozen --python 3.10 pytest -q -n "$N310"); }
cmd_ruff-kr() { (cd kr && uv run --frozen ruff check .); }
cmd_ruff-kiro() { (cd kr && uv run --frozen ruff check --config ../kiro/ruff.toml ../kiro/kr-remote ../kiro/healthcheck.py ../kiro/guard/hooks/guard.py); }
cmd_cfn-lint() { uv run --frozen --project ci cfn-lint kr/src/kiro_remote/templates/*.yaml; }
cmd_bandit() { uv run --frozen --project ci bandit -q -r kr/src kiro kiro/kr-remote -ll; }
cmd_test-guard() { bash kiro/guard/test-guard.sh; }
cmd_shellcheck() { uvx --from shellcheck-py shellcheck kiro/run.sh kiro/git-credential-tokenvault kiro/guard/hooks/run-guard.sh kiro/guard/test-guard.sh; }

run_step() {
  local name="$1" start
  start=$(date +%s.%N)
  "cmd_$name" >"$OUT/$name.log" 2>&1
  local rc=$?
  printf '%s %s %s\n' "$rc" "$(awk -v a="$start" -v b="$(date +%s.%N)" 'BEGIN{printf "%.1f", b-a}')" "$name" >"$OUT/$name.res"
}

total_start=$(date +%s)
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
