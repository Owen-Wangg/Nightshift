#!/usr/bin/env bash
# Prints the repository's facts. Every line is computed from the checkout; none is typed in.
#   bash tools/stats.sh            full run (collects tests, runs the guard cases; about 1 min)
#   bash tools/stats.sh --quick    skips the pytest collection and the guard run
#   bash tools/stats.sh --json     same rows as one JSON object (combine with --quick)
#   bash tools/stats.sh --github   adds the merged PR count via gh (n/a without gh)
# Needs git and uv, runs from a checkout and changes nothing.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; cd "$ROOT" || exit 2
QUICK=0; JSON=0; GH=0
for a in "$@"; do
  case "$a" in
    --quick) QUICK=1 ;; --json) JSON=1 ;; --github) GH=1 ;;
    -h|--help) sed -n 2,7p "$0"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done
KEYS=(); VALS=()
row() { KEYS+=("$1"); VALS+=("$2"); }
count() { grep -c "$@" 2>/dev/null || true; }
loc() { git ls-files "$@" | grep -E '\.py$' | xargs cat 2>/dev/null | wc -l | tr -d ' '; }

row commit "$(git -P rev-parse --short=12 HEAD)"
row test_files "$(git ls-files 'ns/tests/test_*.py' | wc -l | tr -d ' ')"
if [ "$QUICK" = 0 ]; then
  row tests_collected "$(cd ns && uv run --frozen pytest --collect-only -q 2>/dev/null | grep -oE '^[0-9]+ tests? collected' | grep -oE '^[0-9]+' | head -1)"
  g="$(bash kiro/guard/test-guard.sh 2>&1)"
  row guard_pass "$(printf '%s\n' "$g" | count '^PASS')"
  row guard_fail "$(printf '%s\n' "$g" | count '^FAIL')"
fi
row source_loc_ns_src "$(loc ns/src)"
row test_loc_ns_tests "$(loc ns/tests)"
row invm_loc_kiro "$(loc kiro)"
row cli_commands "$(uv run --project ns --frozen ns --help 2>/dev/null | awk '/^positional/{f=1;next} /^options/{f=0} f&&/^    [a-z]/{n++} END{print n+0}')"
row ci_jobs "$(awk '/^jobs:/{f=1;next} f&&/^[^ #]/{f=0} f&&/^  [A-Za-z0-9_-]+:[[:space:]]*$/{n++} END{print n+0}' .github/workflows/ci.yml)"
row ci_matrix "$(grep -oE '"os":"[a-z-]+","python":"[0-9.]+"' .github/workflows/ci.yml | head -4 | tr -d '"' | tr '\n' ' ' | sed 's/ $//')"
row requires_python "$(grep requires-python ns/pyproject.toml | cut -d'"' -f2)"
row coverage_floor "$(grep -E '^fail_under' ns/pyproject.toml | grep -oE '[0-9]+')"
row iam_wildcard_resources "$(cat ns/src/nightshift/templates/*.yaml | grep -cE 'Resource: *"?\*"?[[:space:]]*$' || true)"
row commits "$(git -P log --oneline | wc -l | tr -d ' ')"
row first_commit_date "$(git -P log --format=%ad --date=short | tail -n 1)"
row last_commit_date "$(git -P log -1 --format=%ad --date=short)"
if [ "$GH" = 1 ]; then
  if command -v gh >/dev/null && command -v jq >/dev/null; then
    row merged_prs "$(gh pr list --state merged --limit 1000 --json number 2>/dev/null | jq length 2>/dev/null || echo n/a)"
  else row merged_prs "n/a"; fi
fi

if [ "$JSON" = 1 ]; then
  printf '{'
  for i in "${!KEYS[@]}"; do
    v="${VALS[$i]}"; [ "$i" -gt 0 ] && printf ', '
    if [[ "$v" =~ ^[0-9]+$ ]]; then printf '"%s": %s' "${KEYS[$i]}" "$v"
    else printf '"%s": "%s"' "${KEYS[$i]}" "${v//\"/\\\"}"; fi
  done
  printf '}\n'
else
  for i in "${!KEYS[@]}"; do printf '%-26s %s\n' "${KEYS[$i]}" "${VALS[$i]}"; done
fi
