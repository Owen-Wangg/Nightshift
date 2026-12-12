#!/bin/bash
# Fail-closed wrapper for guard.py. kiro-cli treats a hook that crashes, times
# out or is missing as "allow" (observed on 3.8.1), and only exit code 2 blocks.
# This wrapper turns every outcome except a clean exit 0 into exit 2.
# Its own timeout (8s) must stay below the hook timeout in kr-guard.json (10s).
#
# The job controls this script's environment (a nested `claude` inherits whatever a
# command put in front of it, and a project settings file can set `env`). So nothing from
# it selects what runs here: absolute /usr/bin paths, a fixed PATH, no KR_GUARD_PY override,
# and a clean environment for python. Only KR_GUARD_PROTECT_TESTS (set by kr-remote)
# and HOME pass through, and the job's PATH as plain data for guard.py to read.
umask 077  # the event file holds tool input (commands, file contents, maybe tokens): owner only
job_path="${PATH:-}"
PATH=/usr/bin:/bin
export PATH
unset LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT BASH_ENV ENV PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONUSERBASE
src="${BASH_SOURCE[0]}"
case "$src" in */*) src_dir="${src%/*}" ;; *) src_dir="." ;; esac
dir="$(cd "$src_dir" && pwd)" || { echo "guard: cannot locate guard.py, blocking" >&2; exit 2; }
err="$(/usr/bin/mktemp 2>/dev/null)" || { echo "guard: mktemp failed, blocking" >&2; exit 2; }
trap '/usr/bin/rm -f "$err"' EXIT
clean_env=("PATH=/usr/bin:/bin" "HOME=${HOME:-/home/agent}" "KR_GUARD_JOB_PATH=$job_path")
if [ -n "${KR_GUARD_PROTECT_TESTS+x}" ]; then clean_env+=("KR_GUARD_PROTECT_TESTS=$KR_GUARD_PROTECT_TESTS"); fi
# guard.pyc is precompiled at image build with this same /usr/bin/python3. It is used only when it
# is newer than guard.py; a missing or stale pyc, or one this python cannot load (exit other than
# 0, 2 or 124), falls back to the source, so the check is never skipped. stdin is kept in a file
# so the fallback sees the same event.
target="$dir/guard.py"
in="$err.in"
trap '/usr/bin/rm -f "$err" "$in"' EXIT
/usr/bin/cat >"$in" 2>/dev/null || { echo "guard: cannot read the event, blocking" >&2; exit 2; }
if [ -f "$dir/guard.pyc" ] && [ "$dir/guard.pyc" -nt "$dir/guard.py" ]; then
  /usr/bin/env -i "${clean_env[@]}" /usr/bin/timeout 8 /usr/bin/python3 -I -S "$dir/guard.pyc" <"$in" 2>"$err"
  rc=$?
  case "$rc" in 0|2|124) target="" ;; esac
fi
if [ -n "$target" ]; then
  /usr/bin/env -i "${clean_env[@]}" /usr/bin/timeout 8 /usr/bin/python3 -I -S "$target" <"$in" 2>"$err"
  rc=$?
fi
if [ "$rc" -eq 0 ]; then exit 0; fi
if [ "$rc" -eq 2 ]; then /usr/bin/cat "$err" >&2; exit 2; fi
echo "guard: hook failed closed (exit $rc, 124 = timeout): $(/usr/bin/head -c 300 "$err")" >&2
exit 2
