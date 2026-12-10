#!/usr/bin/env bash
# ============================================================
# Agent launcher for AgentCore Runtime (Kiro CLI or Claude Code, headless, no browser)
# ============================================================
# This script is baked into the container image and called by kr-remote (kr run),
# kr attach.
# The container already runs as the agent user (USER agent in Dockerfile).
#
# Security model:
#   - The KIRO_API_KEY is fetched ON-DEMAND from Token Vault using the
#     runtime's IAM role (GetWorkloadAccessToken + GetResourceApiKey)
#   - The key never touches disk — it lives only in this shell's memory
#   - Each new PTY session fetches a fresh key (rotation-friendly)
#   - The runtime IAM role is the only principal that can read the key
#
# Authentication methods (tried in order):
#   1. KIRO_API_KEY from AgentCore Identity Token Vault (Pro+ headless)
#   2. Fallback: device-flow login (prints URL + code for browser auth)
#
# Usage (inside the runtime):
#   /app/run.sh                         # interactive kiro-cli
#   /app/run.sh chat "fix the bug"      # non-interactive command, runs as --agent kr-guard
#   /app/run.sh resume "go on"          # same, continues the last conversation
#   /app/run.sh login                   # force re-login via device-flow
#   /app/run.sh --engine claude [--model sonnet|haiku|opus] chat "fix the bug"   # Claude Code on Bedrock
# ============================================================
set -euo pipefail

# Inherit runtime env vars from PID 1 (the container entrypoint) when not already
# set. Shells opened through the runtime shell API don't get them otherwise.
for VAR in AWS_REGION GITHUB_USERNAME GIT_USER_NAME GIT_USER_EMAIL \
           AGENTCORE_WORKLOAD_NAME AGENTCORE_CREDENTIAL_PROVIDER AGENTCORE_GITHUB_CREDENTIAL \
           KR_BUCKET KR_DEVELOPER; do
  if [ -z "${!VAR:-}" ] && [ -r /proc/1/environ ]; then
    VALUE="$(tr '\0' '\n' < /proc/1/environ | sed -n "s/^${VAR}=//p" | head -1)"
    [ -n "$VALUE" ] && export "$VAR=$VALUE"
  fi
done
unset VAR VALUE
export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-${AWS_REGION:-us-west-2}}"
export AWS_REGION="${AWS_REGION:-$AWS_DEFAULT_REGION}"
export HOME="/home/agent"
# kiro-cli's bundled OpenSSL looks for certificates in a build-time path; use the system store.
export SSL_CERT_DIR="${SSL_CERT_DIR:-/etc/pki/tls/certs}"
export SSL_CERT_FILE="${SSL_CERT_FILE:-/etc/pki/tls/certs/ca-bundle.crt}"

WORKLOAD_NAME="${AGENTCORE_WORKLOAD_NAME:-kiro-coding-agent}"
CREDENTIAL_PROVIDER="${AGENTCORE_CREDENTIAL_PROVIDER:-kiro-api-key}"

# Paths of the image. They are plain variables, not environment lookups, so a job cannot
# redirect them. kr/tests/test_image_scripts.py overrides them after sourcing this file with
# KR_RUN_SH_LIB=1, which stops the script right after the function definitions. (The Python
# path in fetch_api_key stays literal: tests substitute it in a copy of this file.)
KR_GITHUB_HELPER="/app/git-credential-tokenvault"
KR_GUARD_DIR="/opt/kr/guard"
KR_GITHUB_RETRY_DELAY=1
KR_CLAUDE_LOG="/opt/kr/claude/kr-claude-log"
KR_CLAUDE_SETTINGS="/etc/claude-code/managed-settings.json"
KR_STEERING_DIR="$HOME/.kiro/steering"
# The only Claude models the runtime role may invoke (alias, then full id). global.* is never allowed.
KR_CLAUDE_SONNET="us.anthropic.claude-sonnet-5-5"
KR_CLAUDE_HAIKU="us.anthropic.claude-haiku-5-5"
KR_CLAUDE_OPUS="us.anthropic.claude-opus-5-5"

# ── Fetch KIRO_API_KEY from AgentCore Identity Token Vault ───
fetch_api_key() {
  # The values reach Python as environment variables, never as part of the source text, so a
  # quote in AGENTCORE_WORKLOAD_NAME cannot change the code that runs. Every failure (missing
  # module, bad region, API error) is caught and reported as one line, with exit status 1.
  KR_REGION="$AWS_DEFAULT_REGION" KR_WORKLOAD="$WORKLOAD_NAME" KR_PROVIDER="$CREDENTIAL_PROVIDER" \
  /opt/kr/bin/python -s -E -W ignore -c "
import os, sys, warnings
warnings.filterwarnings('ignore')
try:
    import boto3
    from botocore.config import Config

    config = Config(connect_timeout=5, read_timeout=10, retries={'max_attempts': 2})
    client = boto3.client('bedrock-agentcore', region_name=os.environ['KR_REGION'], config=config)
    token = client.get_workload_access_token(workloadName=os.environ['KR_WORKLOAD'])['workloadAccessToken']
    key = client.get_resource_api_key(
        workloadIdentityToken=token,
        resourceCredentialProviderName=os.environ['KR_PROVIDER']
    )['apiKey']
    if not key:
        raise RuntimeError('empty apiKey')
    print(key, end='')
except BaseException as e:
    # Only the class and the AWS error code: an exception message can carry request values.
    response = getattr(e, 'response', None)
    code = response.get('Error', {}).get('Code') if isinstance(response, dict) else None
    suffix = ' (' + code + ')' if isinstance(code, str) and code.isalnum() else ''
    print('[identity] Failed to fetch key: ' + type(e).__name__ + suffix, file=sys.stderr)
    sys.exit(1)
"
}

# ── GitHub token check ───────────────────────────────────────
# Fails closed: a helper that errors, or a token GitHub rejects, stops the job (exit 4) with a
# message instead of letting git fail later. No token at all stays a warning (jobs on public
# repositories still work). An expiry check that cannot run is reported, not hidden.
check_github_token() {
  local token="" expires="" expires_ts="" days_left response status attempt=1 errfile
  errfile="$(mktemp)"
  # A throttle or timeout in Token Vault is usually gone a second later: try three times.
  until token="$(printf 'host=github.com\nprotocol=https\n\n' | "$KR_GITHUB_HELPER" get 2>"$errfile")"; do
    if [ "$attempt" -ge 3 ]; then
      echo "[github] ERROR: the credential helper $KR_GITHUB_HELPER failed: $(tr '\n' ' ' < "$errfile" | cut -c1-300). Run: kr keys (then kr doctor)." >&2
      rm -f "$errfile"
      exit 4
    fi
    attempt=$((attempt + 1))
    sleep "$KR_GITHUB_RETRY_DELAY"
  done
  rm -f "$errfile"
  token="$(printf '%s\n' "$token" | sed -n 's/^password=//p')"
  if [ -z "$token" ]; then
    echo "[github] WARNING: Could not retrieve GitHub PAT from Token Vault"
    return 0
  fi
  # The token is written into a curl config below: a quote or a newline would add directives.
  case "$token" in
    *[!A-Za-z0-9_-]*)
      echo "[github] WARNING: the token has unexpected characters; expiry not checked"
      return 0
      ;;
  esac
  echo "[github] Token Vault credential helper ready for ${GITHUB_USERNAME:-x-access-token}"
  # Fine-grained PATs report their expiry in a response header. The token goes to
  # curl on stdin (-K -), so it never appears in the process list.
  if ! response="$(printf 'header = "Authorization: Bearer %s"\n' "$token" \
    | curl -s -m 10 -o /dev/null -D - -K - https://api.github.com/user)"; then
    echo "[github] WARNING: could not reach api.github.com to check the token (curl failed); expiry not checked"
    return 0
  fi
  # Behind a proxy the first status line is "200 Connection established"; the last one is the answer.
  status="$(printf '%s\n' "$response" | { grep -i '^HTTP/' || true; } | tail -1 | sed -n 's/^HTTP[^ ]* \([0-9]*\).*/\1/p')"
  if [ "$status" = "401" ]; then
    echo "[github] ERROR: GitHub rejected the token (HTTP 401): it is expired or revoked. Rotate it with: kr keys." >&2
    exit 4
  fi
  case "$status" in
    2??) ;;
    *) echo "[github] WARNING: api.github.com answered HTTP ${status:-?} to the token check; expiry not checked" ;;
  esac
  expires="$(printf '%s\n' "$response" | sed -n 's/^github-authentication-token-expiration: *//Ip' | tr -d '\r')"
  if [ -n "$expires" ] && expires_ts="$(date -d "$expires" +%s 2>/dev/null)"; then
    days_left=$(( (expires_ts - $(date +%s)) / 86400 ))
    if [ "$days_left" -lt 14 ]; then
      echo "[github] WARNING: GitHub token expires in ${days_left} days (${expires}). Rotate it with: kr keys."
    else
      echo "[github] GitHub token expires ${expires} (${days_left} days)"
    fi
  fi
}

# ── Guard layer (chat and resume only) ───────────────────────
# The guard files are root-owned under /opt/kr/guard. The agent JSON files are copied into
# ~/.kiro/agents at every launch, so a copy a previous job tampered with never survives.
# This is defense in depth (a heuristic hook), not a hard control; see docs/security-guide.md.

# Repository-supplied Kiro configuration that would run code or change tools in a job that has
# --trust-all-tools: MCP servers (.kiro/settings/mcp.json and the rest of settings), hooks and
# agents. They are moved out of the worktree before kiro-cli starts; .kiro/steering is kept.
# Tracked files are hidden from git (skip-worktree) so the move is not committed as a deletion.
quarantine_repo_kiro_config() {
  local name dest="" moved=""
  if [ -L .kiro ]; then
    echo "[guard] ERROR: .kiro in the repository is a symbolic link. Remove it from the branch and start the job again." >&2
    exit 6
  fi
  for name in settings hooks agents; do
    if [ -e ".kiro/$name" ] || [ -L ".kiro/$name" ]; then
      if [ -z "$dest" ]; then
        dest="$HOME/.kr-quarantine/$(date +%s)-$$"
        mkdir -p "$dest" || { echo "[guard] ERROR: could not create $dest." >&2; exit 6; }
      fi
      git ls-files -z -- ".kiro/$name" 2>/dev/null | xargs -0 -r git update-index --skip-worktree -- 2>/dev/null || true
      mv -- ".kiro/$name" "$dest/$name" || { echo "[guard] ERROR: could not set aside .kiro/$name." >&2; exit 6; }
      moved="$moved .kiro/$name"
    fi
  done
  if [ -n "$moved" ]; then
    echo "[guard] set aside repository config:$moved (moved to $dest; .kiro/steering kept)"
  fi
}

install_guard() {
  quarantine_repo_kiro_config
  if [ ! -x "$KR_GUARD_DIR/hooks/run-guard.sh" ]; then
    # Without this check kiro-cli would run the missing hook as "allow".
    echo "[guard] ERROR: $KR_GUARD_DIR/hooks/run-guard.sh is missing or not executable. Rebuild the image: kr admin build-image, then kr upgrade." >&2
    exit 6
  fi
  local src name
  for src in "$KR_GUARD_DIR/kr-guard.json" "$KR_GUARD_DIR"/agents/*.json; do
    [ -f "$src" ] || { echo "[guard] ERROR: $src is missing." >&2; exit 6; }
    name="$(basename "$src")"
    # A project-level agent file with the same name overrides the global one. The quarantine
    # above already moved .kiro/agents away; this stays as a second check.
    if [ -e ".kiro/agents/$name" ] || [ -L ".kiro/agents/$name" ]; then
      echo "[guard] ERROR: the repository contains .kiro/agents/$name, which would replace the guard agent. Remove it from the branch and start the job again." >&2
      exit 6
    fi
  done
  mkdir -p "$HOME/.kiro/agents"
  # A job killed between mktemp and mv leaves its temp file. Only old ones go: jobs started
  # together install at the same moment.
  find "$HOME/.kiro/agents" -maxdepth 1 -name '.install.*' -mmin +10 -delete 2>/dev/null || true
  for src in "$KR_GUARD_DIR/kr-guard.json" "$KR_GUARD_DIR"/agents/*.json; do
    # Jobs started together (kr fan) install at the same moment, and two "cp -f" onto one file
    # can fail with "File exists". A copy to a private temp file plus a rename is atomic.
    local tmp=""
    # The copy is read-only (0444) so an accidental or scripted edit fails; the guard hook also
    # blocks writes to ~/.kiro. The directory belongs to the agent user, so this is not a hard control.
    if ! { tmp="$(mktemp "$HOME/.kiro/agents/.install.XXXXXX")" && cp "$src" "$tmp" \
           && chmod 0444 "$tmp" && mv -f "$tmp" "$HOME/.kiro/agents/$(basename "$src")"; }; then
      rm -f "$tmp"
      echo "[guard] ERROR: could not install $src into ~/.kiro/agents." >&2
      exit 6
    fi
  done
  echo "[guard] kr-guard agent installed"
}

# ── Claude engine ────────────────────────────────────────────
# Maps an alias or a full id to the full id of one of the three allowed models. Prints it.
claude_model_id() {
  case "$1" in
    sonnet|"$KR_CLAUDE_SONNET") printf '%s' "$KR_CLAUDE_SONNET" ;;
    haiku|"$KR_CLAUDE_HAIKU") printf '%s' "$KR_CLAUDE_HAIKU" ;;
    opus|"$KR_CLAUDE_OPUS") printf '%s' "$KR_CLAUDE_OPUS" ;;
    *) return 1 ;;
  esac
}

# The steering kiro-cli loads on every turn from the steering folder (inclusion: always, or no
# inclusion line), front matter removed, written to file $1. Every other file (manual, fileMatch) is
# left out of the text and listed with its path at the end, so Claude reads the ones that match the
# task, the same split Kiro gets (it loads the always files and reads the listed ones on demand).
claude_steering() {
  local out="$1" f inclusion
  local -a on_demand=()
  : > "$out"
  for f in "$KR_STEERING_DIR"/*.md; do
    [ -f "$f" ] || continue
    inclusion="$(awk 'NR==1 && $0!~/^---[ \t]*$/ {exit} NR>1 && /^---[ \t]*$/ {exit} NR>1 && /^inclusion:/ {sub(/^inclusion:[ \t]*/, ""); print; exit}' "$f" | tr -d "\r\"' ")"
    case "$inclusion" in
      ""|always) ;;
      *) on_demand+=("$f"); continue ;;
    esac
    awk 'NR==1 && /^---[ \t]*$/ {fm=1; next} fm && /^---[ \t]*$/ {fm=0; next} !fm' "$f" >> "$out"
    printf '\n\n' >> "$out"
  done
  if [ "${#on_demand[@]}" -gt 0 ]; then
    {
      printf '## Steering files to read on demand\n\nThese files are not loaded every turn. Read the ones that match the task with your file-read tool:\n\n'
      for f in "${on_demand[@]}"; do printf -- '- %s\n' "$f"; done
    } >> "$out"
  fi
}

install_claude_guard() {
  if [ ! -x "$KR_GUARD_DIR/hooks/run-guard.sh" ]; then
    echo "[guard] ERROR: $KR_GUARD_DIR/hooks/run-guard.sh is missing or not executable. Rebuild the image: kr admin build-image, then kr upgrade." >&2
    exit 6
  fi
  if [ ! -r "$KR_CLAUDE_SETTINGS" ] || [ ! -x "$KR_CLAUDE_LOG" ]; then
    echo "[guard] ERROR: $KR_CLAUDE_SETTINGS or $KR_CLAUDE_LOG is missing. Rebuild the image: kr admin build-image, then kr upgrade." >&2
    exit 6
  fi
  echo "[guard] Claude Code managed settings found; PreToolUse guard hook active"
}

# Runs claude with its output piped through kr-claude-log. Not exec'd: the filter needs this shell
# alive. claude writes to a fifo that the filter reads, so $! is claude itself and its exit
# status is the result; SIGTERM, SIGINT and SIGHUP are forwarded to claude.
run_claude() {
  local tmp fifo cpid lpid rc=0
  tmp="$(mktemp -d)" || exit 2
  fifo="$tmp/log"
  mkfifo "$fifo" || { rm -rf "$tmp"; exit 2; }
  export KR_CLAUDE_SESSION_FILE="${KR_CLAUDE_SESSION_FILE:-$tmp/session-id}"
  claude_log < "$fifo" &
  lpid=$!
  claude "$@" < /dev/null > "$fifo" 2>&1 &
  cpid=$!
  trap 'kill -TERM "$cpid" 2>/dev/null || true' TERM INT HUP
  wait "$cpid" || rc=$?
  while kill -0 "$cpid" 2>/dev/null; do wait "$cpid" || rc=$?; done
  trap - TERM INT HUP
  # The filter ends when claude and everything it started closed the fifo; do not wait for ever.
  for _ in $(seq 1 50); do kill -0 "$lpid" 2>/dev/null || break; sleep 0.2; done
  kill "$lpid" 2>/dev/null || true
  wait "$lpid" 2>/dev/null || true
  rm -rf "$tmp"
  return "$rc"
}

# ── Engine adapters ──────────────────────────────────────────
# Each engine has one set of functions: check_model, check_action, auth, login and run, plus its
# steering (claude_steering above; kiro-cli reads the steering folder itself) and its log formatting
# (claude_log, a filter on Claude Code's stream-json output; kiro-cli prints plain text). The single
# case on ENGINE below the argument loop picks the set, so the main flow has no engine tests.

claude_log() { "$KR_CLAUDE_LOG"; }

# The Claude engine allows three models only; the alias or the full id is accepted.
claude_check_model() {
  if [ -z "$MODEL_SET" ]; then MODEL="sonnet"; fi
  if ! CLAUDE_MODEL_ID="$(claude_model_id "$MODEL")"; then
    echo "[args] --model $MODEL is not allowed for the claude engine. Use sonnet ($KR_CLAUDE_SONNET), haiku ($KR_CLAUDE_HAIKU) or opus ($KR_CLAUDE_OPUS)." >&2
    exit 2
  fi
}
kiro_check_model() { :; }

claude_check_action() {
  case "$ACTION" in
    chat|resume) ;;
    *) echo "[args] --engine claude supports only chat and resume" >&2; exit 2 ;;
  esac
}
kiro_check_action() { :; }

# Sets KIRO_API_KEY (empty for Claude) and starts the GitHub token check when the action uses git.
claude_auth() {
  # Claude Code signs its Bedrock calls with the runtime IAM role: no Kiro key is fetched.
  KIRO_API_KEY=""
  GH_OUT="$(mktemp)"; GH_ERR="$(mktemp)"
  check_github_token >"$GH_OUT" 2>"$GH_ERR" &
  GH_PID=$!
  echo "[auth] Claude engine: using the runtime IAM role (no Kiro API key)"
  export KIRO_API_KEY
  unset KIRO_API_KEY
}
kiro_auth() {
  if [ "$ACTION" = "login" ]; then
    KIRO_API_KEY=""
  else
    # The GitHub check is independent of the key fetch: start it now and collect it below, so the
    # two Token Vault round trips overlap. Its output and exit status are replayed in the old place.
    case "$ACTION" in
      chat|resume)
        GH_OUT="$(mktemp)"; GH_ERR="$(mktemp)"
        check_github_token >"$GH_OUT" 2>"$GH_ERR" &
        GH_PID=$!
        ;;
    esac
    echo "[auth] Fetching KIRO_API_KEY from AgentCore Identity Token Vault..."
    KIRO_API_KEY="$(fetch_api_key)" || KIRO_API_KEY=""
  fi
  export KIRO_API_KEY
  if [ -n "$KIRO_API_KEY" ]; then
    echo "[auth] KIRO_API_KEY retrieved successfully (Pro+ headless mode)"
  elif [ "$ACTION" = "login" ]; then
    :
  elif [ "$ACTION" = "interactive" ] && [ -t 0 ]; then
    echo "[auth] WARNING: Could not retrieve KIRO_API_KEY from Token Vault"
    echo "[auth] Falling back to device-flow login..."
  else
    # A job (chat, resume, passthrough) or a detached session: device-flow login would wait for a person forever.
    echo "[auth] ERROR: Could not retrieve KIRO_API_KEY from Token Vault. Run: kr keys (then kr doctor)." >&2
    if [ -n "${GH_PID:-}" ]; then kill "$GH_PID" 2>/dev/null || true; rm -f "$GH_OUT" "$GH_ERR"; fi
    exit 3
  fi
}

claude_login() { :; }
kiro_login() {
  if [ "$ACTION" = "login" ] || [ -z "$KIRO_API_KEY" ]; then
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "  Starting device-flow login..."
    echo "  A URL and code will appear. Open the URL in your browser."
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo ""
    exec kiro-cli login --use-device-flow
  fi
}

claude_run() {
  install_claude_guard
  STEER="$(mktemp)"
  claude_steering "$STEER"
  export CLAUDE_CODE_USE_BEDROCK=1 AWS_REGION=ca-central-1 AWS_DEFAULT_REGION=ca-central-1
  export ANTHROPIC_MODEL="$CLAUDE_MODEL_ID"
  export ANTHROPIC_DEFAULT_SONNET_MODEL="$KR_CLAUDE_SONNET" ANTHROPIC_DEFAULT_HAIKU_MODEL="$KR_CLAUDE_HAIKU" \
         ANTHROPIC_DEFAULT_OPUS_MODEL="$KR_CLAUDE_OPUS" ANTHROPIC_SMALL_FAST_MODEL="$KR_CLAUDE_HAIKU"
  export DISABLE_TELEMETRY=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1 DISABLE_ERROR_REPORTING=1
  unset ANTHROPIC_BEDROCK_REGION_PREFIX ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN
  RESUME_ARGS=()
  if [ "$ACTION" = "resume" ]; then
    # kr-remote keeps the session id of the job it continues in the file KR_CLAUDE_SESSION_FILE names.
    SESSION_ID=""
    if [ -n "${KR_CLAUDE_RESUME_FILE:-}" ] && [ -r "$KR_CLAUDE_RESUME_FILE" ]; then
      SESSION_ID="$(tr -dc 'A-Za-z0-9-' < "$KR_CLAUDE_RESUME_FILE" | head -c 100)"
    fi
    if [ -n "$SESSION_ID" ]; then RESUME_ARGS=(--resume "$SESSION_ID"); else RESUME_ARGS=(--continue); fi
  fi
  rc=0
  run_claude ${RESUME_ARGS[@]+"${RESUME_ARGS[@]}"} -p "$PROMPT" --output-format stream-json --verbose \
    --permission-mode bypassPermissions --model "$CLAUDE_MODEL_ID" --append-system-prompt-file "$STEER" || rc=$?
  rm -f "$STEER"
  exit "$rc"
}

kiro_run() {
  case "$ACTION" in
    interactive)
      # Only an explicit --model touches the settings file, and it keeps the other keys.
      if [ -n "$MODEL_SET" ]; then
        mkdir -p "$HOME/.kiro/settings"
        settings="$HOME/.kiro/settings/cli.json"
        [ -s "$settings" ] || echo '{}' > "$settings"
        if jq --arg m "$MODEL" '. + {"chat.defaultModel": $m}' "$settings" > "$settings.tmp.$$"; then
          mv -f "$settings.tmp.$$" "$settings"
        else
          rm -f "$settings.tmp.$$"
        fi
      fi
      exec kiro-cli
      ;;
    chat)
      install_guard
      exec kiro-cli chat ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"} --agent kr-guard --no-interactive --trust-all-tools -- "$PROMPT"
      ;;
    resume)
      # Continue the most recent conversation of this directory. kr-remote restored the saved conversation
      # files from the job folder (shared storage) before calling this, so it also works on a fresh session.
      install_guard
      exec kiro-cli chat ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"} --agent kr-guard --resume --no-interactive --trust-all-tools -- "$PROMPT"
      ;;
    *)
      exec kiro-cli "$ACTION" "$@"
      ;;
  esac
}

# Tests source this file for the functions above and stop here (executing it fails closed).
if [ -n "${KR_RUN_SH_LIB:-}" ]; then return 0; fi

# ── Parse --model flag and the action ────────────────────────
# Arguments are read before anything touches the network, so a bad call fails at once and
# login does not need a Token Vault key.
# --model is read only in front of the action word (kr-remote puts it there), so a prompt
# that mentions "--model" is left alone. "--model=x" works too; "--" ends the options.
MODEL="auto"
MODEL_SET=""
ENGINE="kiro"
while [ $# -gt 0 ]; do
  case "$1" in
    --engine|--engine=*)
      if [ "$1" = "--engine" ]; then
        if [ $# -lt 2 ]; then value=""; else value="$2"; fi
        used=2
      else
        value="${1#--engine=}"
        used=1
      fi
      case "$value" in
        kiro|claude) ENGINE="$value" ;;
        *) echo "[args] --engine must be kiro or claude" >&2; exit 2 ;;
      esac
      shift "$used"
      ;;
    --model|--model=*)
      if [ "$1" = "--model" ]; then
        if [ $# -lt 2 ]; then value=""; else value="$2"; fi
        used=2
      else
        value="${1#--model=}"
        used=1
      fi
      if [ -z "$value" ] || [ "${value#-}" != "$value" ]; then
        echo "[args] --model needs a value" >&2
        exit 2
      fi
      if ! [[ $value =~ ^[A-Za-z0-9._:/-]+$ ]]; then
        echo "[args] --model value has characters that are not allowed" >&2
        exit 2
      fi
      MODEL="$value"
      MODEL_SET=1
      shift "$used"
      ;;
    --) shift; break ;;
    *) break ;;
  esac
done
unset value used

# One case picks the adapter functions of the engine (defined above); the rest of the script has no engine tests.
case "$ENGINE" in
  kiro)
    ENGINE_CHECK_MODEL=kiro_check_model; ENGINE_CHECK_ACTION=kiro_check_action; ENGINE_AUTH=kiro_auth
    ENGINE_LOGIN=kiro_login; ENGINE_RUN=kiro_run ;;
  claude)
    ENGINE_CHECK_MODEL=claude_check_model; ENGINE_CHECK_ACTION=claude_check_action; ENGINE_AUTH=claude_auth
    ENGINE_LOGIN=claude_login; ENGINE_RUN=claude_run ;;
esac

"$ENGINE_CHECK_MODEL"

# The model goes on the command line for jobs. A shared settings file would let parallel
# jobs overwrite each other's choice; it is only written for interactive sessions.
MODEL_ARGS=()
if [ "$MODEL" != "auto" ]; then MODEL_ARGS=(--model "$MODEL"); fi

# ── Determine the action ─────────────────────────────────────
ACTION="${1:-interactive}"
case "$ACTION" in
  -h|--help|help)
    sed -n '/^# Usage/,/^# =====/p' "$0" | sed '$d; s/^# \{0,1\}//'
    exit 0
    ;;
esac
shift 2>/dev/null || true
PROMPT="$*"
"$ENGINE_CHECK_ACTION"
case "$ACTION" in
  chat|resume)
    if [ -z "$PROMPT" ]; then
      echo "[args] a prompt is required for $ACTION" >&2
      exit 2
    fi
    # Without a real job directory the guard setup would treat $HOME/.kiro as repository config.
    if [ -z "${KIRO_WORKDIR:-}" ] || [ ! -d "$KIRO_WORKDIR" ] \
       || [ "$(cd "$KIRO_WORKDIR" && pwd -P)" = "$(cd "$HOME" && pwd -P)" ]; then
      echo "[args] $ACTION needs KIRO_WORKDIR set to an existing directory other than \$HOME" >&2
      exit 2
    fi
    ;;
esac

# ── Engine authentication (every action except an explicit login) ──
"$ENGINE_AUTH"

# kr sets KIRO_WORKDIR to the job's git worktree; Kiro keeps conversations per directory.
cd "${KIRO_WORKDIR:-$HOME}" || { echo "[args] cannot enter ${KIRO_WORKDIR:-$HOME}" >&2; exit 2; }

# Commit as the developer when the runtime provides an identity.
if [ -n "${GIT_USER_NAME:-}" ]; then
  export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-$GIT_USER_NAME}" GIT_COMMITTER_NAME="${GIT_COMMITTER_NAME:-$GIT_USER_NAME}"
fi
if [ -n "${GIT_USER_EMAIL:-}" ]; then
  export GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-$GIT_USER_EMAIL}" GIT_COMMITTER_EMAIL="${GIT_COMMITTER_EMAIL:-$GIT_USER_EMAIL}"
fi

# ── Login flow (Kiro: explicit or fallback; Claude has none) ─
"$ENGINE_LOGIN"

# ── GitHub credentials ───────────────────────────────────────
# git fetches the PAT from Token Vault on demand through /app/git-credential-tokenvault (set
# system-wide in the Dockerfile), so the token is never written to disk. Remove a file left
# by older images.
rm -f "$HOME/.git-credentials"
# Only jobs that use git need a valid token; an interactive shell or a passthrough command
# must not fail (or wait for api.github.com) because of it.
if [ -n "${GH_PID:-}" ]; then
  gh_rc=0
  wait "$GH_PID" || gh_rc=$?
  cat "$GH_OUT"
  cat "$GH_ERR" >&2
  rm -f "$GH_OUT" "$GH_ERR"
  [ "$gh_rc" -eq 0 ] || exit "$gh_rc"
fi

# ── Launch the engine ────────────────────────────────────────
"$ENGINE_RUN" "$@"
