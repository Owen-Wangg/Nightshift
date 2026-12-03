#!/usr/bin/env bash
# Fail-closed wrapper for guard.py. kiro-cli treats a hook that crashes, times
# out or is missing as "allow" (observed on 3.8.1), and only exit code 2 blocks.
# This wrapper turns every outcome except a clean exit 0 into exit 2.
# Its own timeout (8s) must stay below the hook timeout in kr-guard.json (10s).
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
err="$(mktemp 2>/dev/null)" || { echo "guard: mktemp failed, blocking" >&2; exit 2; }
trap 'rm -f "$err"' EXIT
timeout 8 python3 -I -S "${KR_GUARD_PY:-$dir/guard.py}" 2>"$err"
rc=$?
if [ "$rc" -eq 0 ]; then exit 0; fi
if [ "$rc" -eq 2 ]; then cat "$err" >&2; exit 2; fi
echo "guard: hook failed closed (exit $rc, 124 = timeout): $(head -c 300 "$err")" >&2
exit 2
