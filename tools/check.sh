#!/usr/bin/env bash
# Run every project check in parallel. One output file per step, one summary
# line per step, the tail of each failed step, non-zero exit if any failed.
# Steps whose inputs did not change are skipped (and listed). Changed paths come
# from git diff against the merge base with upstream/main (then origin/main).
# --all, CI=true or KR_CHECK_ALL=1 runs every step in full; so does no merge base.
# Every step starts at once and the results print in step order (lint first).
# A diff where every changed path is under docs/changes/ or docs/research/ skips pytest-default. Any other
# .md or docs/ file (steering, user guide, flag table) is read by tests, so it keeps the run.
# Lint (ruff-kr, ruff-kiro) runs first; a lint failure prints and exits before the test steps start.
# --all and CI=true start every step at once. When kr/src changed but no 3.10 pytest run is due, a quick
# py310-import step imports every nightshift module on Python 3.10 (catches tomllib, 3.11-only APIs).
# Office browser step (pytest-office-browser): only on a diff run, never with --all or CI (CI runs every
# Chromium file in the image). Changed office_static/m-X.js maps to tests/test_office_browser_m_X.py; any
# other office file (office.js, index.html, demo.js, office.py) maps to a 3-file smoke set. At most 3 files
# run (the conftest guard limit); the rest are listed as left to CI. Without playwright-cli the step is
# skipped with a hint to run it remotely. KR_ALLOW_ALL_BROWSER is never set here.
# Tuning: KR_CHECK_NBROWSER sets its -n value, KR_CHECK_NDEFAULT / KR_CHECK_N310 set the pytest -n values and KR_GUARD_TEST_JOBS
# the guard workers (default: cores * 5 / 8 each when two or more of them run, all cores for a lone one).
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
if [ "$RUN_ALL" -eq 0 ] && [ -n "$CHANGED" ] && ! printf '%s\n' "$CHANGED" | grep -Evq '^docs/(changes|research)/'; then
  DOCS_ONLY=1
fi

if [ "$DOCS_ONLY" -eq 1 ]; then
  skip_step pytest-default "docs-only change under docs/changes or docs/research (--all runs it)"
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
    if changed '^kr/src/'; then add_step py310-import; fi
  fi
fi

if changed '^(kr/src/|kiro/|ci/)'; then add_step bandit; else skip_step bandit "no file under kr/src, kiro or ci changed"; fi
if changed '^(kiro/guard/|kiro/run\.sh$)'; then add_step test-guard; else skip_step test-guard "no file under kiro/guard changed"; fi
if changed '^(kr/src/nightshift/templates/|ci/)'; then add_step cfn-lint; else skip_step cfn-lint "no CloudFormation template changed"; fi
# Office browser tests: map changed office files to test files, max 3 (see header).
BROWSER_FILES=()
BROWSER_LEFT=()
BROWSER_MAX=3
OFFICE_SMOKE=(test_office_browser_page.py test_office_browser_modules.py test_office_browser_header.py)
if [ "$RUN_ALL" -eq 1 ]; then
  skip_step pytest-office-browser "--all and CI do not run Chromium tests (CI runs them in the image)"
else
  browser_want=()
  while IFS= read -r f; do
    case "$f" in
      kr/src/nightshift/office_static/m-*.js)
        b="${f##*/m-}"; b="${b%.js}"
        browser_want+=("test_office_browser_m_${b//-/_}.py") ;;
      kr/src/nightshift/office.py|kr/src/nightshift/office_static/*)
        browser_want+=("${OFFICE_SMOKE[@]}") ;;
      kr/tests/test_office_browser*.py) browser_want+=("${f##*/}") ;;
    esac
  done <<<"$CHANGED"
  for t in ${browser_want[@]+"${browser_want[@]}"}; do
    [ -f "kr/tests/$t" ] || continue
    case " ${BROWSER_FILES[*]-} ${BROWSER_LEFT[*]-} " in *" tests/$t "*) continue ;; esac
    if [ "${#BROWSER_FILES[@]}" -lt "$BROWSER_MAX" ]; then BROWSER_FILES+=("tests/$t"); else BROWSER_LEFT+=("tests/$t"); fi
  done
  if [ "${#BROWSER_FILES[@]}" -eq 0 ]; then
    skip_step pytest-office-browser "no office file changed"
  elif ! command -v playwright-cli >/dev/null 2>&1; then
    skip_step pytest-office-browser "playwright-cli not installed; run remotely: ns exec \"cd kr && KR_BROWSER_TESTS=1 uv run pytest -q -n 4 ${BROWSER_FILES[*]}\""
    BROWSER_FILES=()
  else
    add_step pytest-office-browser
    if [ "${#BROWSER_LEFT[@]}" -gt 0 ]; then skip_step pytest-office-browser-rest "left to CI (max $BROWSER_MAX files): ${BROWSER_LEFT[*]}"; fi
  fi
fi
LINT_STEPS=(ruff-kr ruff-kiro)
add_step ruff-kr
add_step ruff-kiro
if changed '^kiro/(run\.sh|git-credential-tokenvault|guard/hooks/run-guard\.sh|guard/test-guard\.sh)$'; then add_step shellcheck; else skip_step shellcheck "none of the checked shell scripts changed"; fi

# Split the cores: the default run, the 3.10 run and the guard test spend much of their time waiting on
# sleeps, tmux and subprocess starts, so about CORES * 5 / 8 workers each (5 / 5 / 5 on 8 cores) fill
# that idle time. Measured about 9 s faster than 3 / 3 / 2; 8 / 8 / 4 gave timing failures, so never give
# every run every core while another runs. A pytest run that is alone gets every core.
HAVE_DEFAULT=0; HAVE_310=0; HAVE_GUARD=0; HAVE_BROWSER=0
case " ${STEPS[*]} " in *" pytest-default "*) HAVE_DEFAULT=1 ;; esac
case " ${STEPS[*]} " in *" pytest-py310 "*) HAVE_310=1 ;; esac
case " ${STEPS[*]} " in *" test-guard "*) HAVE_GUARD=1 ;; esac
case " ${STEPS[*]} " in *" pytest-office-browser "*) HAVE_BROWSER=1 ;; esac
SHARE=$CORES
if [ $(( HAVE_DEFAULT + HAVE_310 + HAVE_GUARD + HAVE_BROWSER )) -ge 2 ]; then SHARE=$(( CORES * 5 / 8 )); fi
[ "$SHARE" -lt 1 ] && SHARE=1
GUARD_DEF=$SHARE
N310_DEF=$SHARE
ND_DEF=$SHARE
if [ "${#PY310_FILES[@]}" -gt 0 ] && [ "$N310_DEF" -gt "${#PY310_FILES[@]}" ]; then N310_DEF="${#PY310_FILES[@]}"; fi
NDEFAULT="${KR_CHECK_NDEFAULT:-$ND_DEF}"
N310="${KR_CHECK_N310:-$N310_DEF}"
[ "$N310" -lt 1 ] && N310=1
GUARD_JOBS="${KR_GUARD_TEST_JOBS:-$GUARD_DEF}"
# Chromium is heavy: at most 6 workers, the core share, and one per file.
NB_DEF=$SHARE
[ "$NB_DEF" -gt 6 ] && NB_DEF=6
[ "${#BROWSER_FILES[@]}" -gt 0 ] && [ "$NB_DEF" -gt "${#BROWSER_FILES[@]}" ] && NB_DEF="${#BROWSER_FILES[@]}"
NBROWSER="${KR_CHECK_NBROWSER:-$NB_DEF}"
[ "$NBROWSER" -lt 1 ] && NBROWSER=1

cmd_pytest-default() { (cd kr && env -u KR_BUCKET -u KR_DEVELOPER uv run --frozen pytest -q -n "$NDEFAULT"); }
# Own virtualenv so the two pytest runs do not rebuild each other's environment.
cmd_pytest-py310() { (cd kr && env -u KR_BUCKET -u KR_DEVELOPER UV_PROJECT_ENVIRONMENT="$ROOT/kr/.venv-py310" uv run --frozen --python 3.10 pytest -q -n "$N310" ${PY310_FILES[@]+"${PY310_FILES[@]}"}); }
# Import every nightshift module on Python 3.10 (own virtualenv): a 3.11-only import or API fails here.
cmd_py310-import() { (cd kr && UV_PROJECT_ENVIRONMENT="$ROOT/kr/.venv-py310" uv run --frozen --python 3.10 python -c 'import importlib, pkgutil, nightshift; [importlib.import_module(m.name) for m in pkgutil.walk_packages(nightshift.__path__, "nightshift.")]'); }
cmd_pytest-office-browser() { (cd kr && unset KR_BUCKET KR_DEVELOPER && KR_BROWSER_TESTS=1 uv run --frozen pytest -q -p no:cacheprovider -n "$NBROWSER" "${BROWSER_FILES[@]}"); }
cmd_ruff-kr() { (cd kr && uv run --frozen ruff check .); }
cmd_ruff-kiro() { (cd kr && uv run --frozen ruff check --config ../kiro/ruff.toml ../kiro/kr-remote ../kiro/healthcheck.py ../kiro/guard/hooks/guard.py); }
cmd_cfn-lint() { uv run --frozen --project ci cfn-lint kr/src/nightshift/templates/*.yaml; }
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
# Lint first: it takes a few seconds, and a lint failure makes the test results moot, so print it and
# exit before the test steps start. --all and CI=true start every step at once and report everything.
# A failed lint step always exits non-zero here; nothing turns a failure into a pass.
if [ "$RUN_ALL" -eq 0 ]; then
  for s in "${LINT_STEPS[@]}"; do run_step "$s" & done
  wait
  lint_failed=0
  for s in "${LINT_STEPS[@]}"; do
    read -r rc _ <"$OUT/$s.res" || rc=1
    [ "$rc" -ne 0 ] && lint_failed=1
  done
  if [ "$lint_failed" -eq 1 ]; then
    for s in "${LINT_STEPS[@]}"; do
      read -r rc secs _ <"$OUT/$s.res" || { rc=1; secs=0; }
      if [ "$rc" -eq 0 ]; then
        printf '%-14s %6ss  pass\n' "$s" "$secs"
      else
        printf '%-14s %6ss  FAIL (exit %s)\n' "$s" "$secs" "$rc"
        printf '\n--- %s: last %s lines of %s ---\n' "$s" "$TAIL_LINES" "$OUT/$s.log"
        tail -n "$TAIL_LINES" "$OUT/$s.log"
      fi
    done
    printf '\nlint failed, test steps not started; total %ss, step output in %s\n' "$(( $(date +%s) - total_start ))" "$OUT"
    exit 1
  fi
fi
# Then every other step starts together. Results print in step order afterwards.
for s in "${STEPS[@]}"; do
  case " ${LINT_STEPS[*]} " in *" $s "*) [ "$RUN_ALL" -eq 0 ] && continue ;; esac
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
