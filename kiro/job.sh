#!/usr/bin/env bash
# ============================================================
# Detached Kiro jobs for AgentCore Runtime.
# ============================================================
# Runs a prompt inside tmux so it keeps going when the client disconnects.
# Job files live on shared storage, so logs survive the microVM:
#   /mnt/s3files/jobs/<id>/prompt      the prompt text
#   /mnt/s3files/jobs/<id>/mode        chat | resume
#   /mnt/s3files/jobs/<id>/output.log  everything Kiro printed
#   /mnt/s3files/jobs/<id>/started_at  ISO timestamp
#   /mnt/s3files/jobs/<id>/exit_code   written when the job ends
# A marker in /tmp/agent-jobs/<id> (local to this microVM) tells
# healthcheck.py to report HealthyBusy, which keeps the session alive
# past the idle timeout while the job runs.
#
# Usage:
#   job.sh start <id> <chat|resume> [--model M]   (prompt on stdin)
#   job.sh logs <id> [--follow]
#   job.sh status [<id>]
# ============================================================
set -euo pipefail

JOBS_DIR="${JOBS_DIR:-/mnt/s3files/jobs}"
MARKER_DIR="/tmp/agent-jobs"

job_state() {
  local dir="$JOBS_DIR/$1" now beat
  if [ -f "$dir/exit_code" ]; then
    echo "finished (exit $(cat "$dir/exit_code"))"
    return
  fi
  now=$(date +%s); beat=$(cat "$dir/heartbeat" 2>/dev/null || echo 0)
  if [ $((now - beat)) -lt 90 ]; then
    echo "running"
  else
    echo "stopped (session ended before the job finished)"
  fi
}

cmd_start() {
  local id="$1" mode="$2"; shift 2
  local dir="$JOBS_DIR/$id"
  if tmux has-session -t "$id" 2>/dev/null; then
    echo "[job] $id is already running" >&2
    exit 1
  fi
  mkdir -p "$dir" "$MARKER_DIR"
  # Keep the previous job's log when a follow-up runs in the same session.
  if [ -s "$dir/output.log" ]; then
    mv "$dir/output.log" "$dir/output-$(tr -d ':' < "$dir/started_at").log"
  fi
  cat > "$dir/prompt"
  echo "$mode" > "$dir/mode"
  printf '%s\n' "$@" > "$dir/args"
  rm -f "$dir/exit_code"
  : > "$dir/output.log"
  date -u +%Y-%m-%dT%H:%M:%SZ > "$dir/started_at"
  date +%s > "$dir/heartbeat"
  touch "$MARKER_DIR/$id"
  tmux new-session -d -s "$id" -x 200 -y 50 "/app/job.sh _run '$id'"
  echo "[job] started $id"
}

cmd_run() {
  local id="$1" dir="$JOBS_DIR/$1"
  local mode; mode="$(cat "$dir/mode")"
  local -a extra=()
  mapfile -t extra < "$dir/args"
  [ "${#extra[@]}" -eq 1 ] && [ -z "${extra[0]}" ] && extra=()
  # Heartbeat on shared storage so other microVMs can tell the job is alive.
  ( while true; do date +%s > "$dir/heartbeat"; sleep 30; done ) &
  local beat_pid=$!
  set +e
  /app/run.sh "${extra[@]}" "$mode" "$(cat "$dir/prompt")" 2>&1 | tee -a "$dir/output.log"
  local code="${PIPESTATUS[0]}"
  set -e
  kill "$beat_pid" 2>/dev/null || true
  echo "$code" > "$dir/exit_code"
  rm -f "$MARKER_DIR/$id"
  printf '\n[job] finished with exit code %s\n' "$code" | tee -a "$dir/output.log"
}

cmd_logs() {
  local id="$1" follow="${2:-}" dir="$JOBS_DIR/$1"
  if [ ! -f "$dir/output.log" ]; then
    echo "[job] no job $id" >&2
    exit 1
  fi
  if [ "$follow" = "--follow" ] && tmux has-session -t "$id" 2>/dev/null; then
    tail -n +1 -F "$dir/output.log" &
    local tail_pid=$!
    while tmux has-session -t "$id" 2>/dev/null; do sleep 2; done
    sleep 1
    kill "$tail_pid" 2>/dev/null || true
  else
    cat "$dir/output.log"
  fi
  echo "[job] $id: $(job_state "$id")"
}

cmd_status() {
  if [ -n "${1:-}" ]; then
    echo "$1  $(job_state "$1")"
    return
  fi
  [ -d "$JOBS_DIR" ] || { echo "[job] no jobs yet"; return; }
  local dir id
  for dir in $(ls -1dt "$JOBS_DIR"/*/ 2>/dev/null | head -20); do
    id="$(basename "$dir")"
    printf '%s  %s  %s  %s\n' "$(cat "$dir/started_at" 2>/dev/null)" "$id" "$(job_state "$id")" \
      "$(head -c 70 "$dir/prompt" 2>/dev/null | tr '\n' ' ')"
  done
}

case "${1:-}" in
  start)  shift; cmd_start "$@" ;;
  _run)   shift; cmd_run "$@" ;;
  logs)   shift; cmd_logs "$@" ;;
  status) shift; cmd_status "$@" ;;
  *) echo "usage: job.sh start|logs|status ..." >&2; exit 2 ;;
esac
