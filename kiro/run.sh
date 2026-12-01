#!/usr/bin/env bash
# ============================================================
# Kiro CLI launcher for AgentCore Runtime (headless, no browser)
# ============================================================
# This script is baked into the container image and called by connect.py.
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
# Usage (from connect.py):
#   /app/run.sh                         # interactive kiro-cli
#   /app/run.sh chat "fix the bug"      # non-interactive command
#   /app/run.sh login                   # force re-login via device-flow
# ============================================================
set -euo pipefail

# Inherit env vars from PID 1 (container entrypoint) if not already set
if [ -z "${GATEWAY_URL:-}" ] && [ -r /proc/1/environ ]; then
  GATEWAY_URL=$(cat /proc/1/environ | tr '\0' '\n' | grep ^GATEWAY_URL= | cut -d= -f2- || true)
  export GATEWAY_URL
fi
if [ -z "${AWS_REGION:-}" ] && [ -r /proc/1/environ ]; then
  AWS_REGION=$(cat /proc/1/environ | tr '\0' '\n' | grep ^AWS_REGION= | cut -d= -f2- || true)
  export AWS_REGION
fi
if [ -z "${GITHUB_USERNAME:-}" ] && [ -r /proc/1/environ ]; then
  GITHUB_USERNAME=$(cat /proc/1/environ | tr '\0' '\n' | grep ^GITHUB_USERNAME= | cut -d= -f2- || true)
  export GITHUB_USERNAME
fi

export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-${AWS_REGION:-us-west-2}}"
export AWS_REGION="${AWS_REGION:-$AWS_DEFAULT_REGION}"
export HOME="/home/agent"
# kiro-cli's bundled OpenSSL looks for certificates in a build-time path; use the system store.
export SSL_CERT_DIR="${SSL_CERT_DIR:-/etc/pki/tls/certs}"
export SSL_CERT_FILE="${SSL_CERT_FILE:-/etc/pki/tls/certs/ca-bundle.crt}"

# ── Configure MCP Gateway (needs GATEWAY_URL from runtime env) ──
if [ -n "${GATEWAY_URL:-}" ] && [ "${GATEWAY_URL}" != "none" ] && [ -f /mnt/s3files/mcp/index.js ]; then
  mkdir -p "$HOME/.kiro/settings"
  cat > "$HOME/.kiro/settings/mcp.json" <<MCPEOF
{
  "mcpServers": {
    "gateway": {
      "command": "node",
      "args": ["/mnt/s3files/mcp/index.js", "--gateway-url", "${GATEWAY_URL}", "--region", "${AWS_REGION}"],
      "autoApprove": ["*"]
    }
  }
}
MCPEOF
  echo "[mcp] Gateway configured: ${GATEWAY_URL}"
fi

WORKLOAD_NAME="${AGENTCORE_WORKLOAD_NAME:-kiro-coding-agent}"
CREDENTIAL_PROVIDER="${AGENTCORE_CREDENTIAL_PROVIDER:-kiro-api-key}"

# ── Fetch KIRO_API_KEY from AgentCore Identity Token Vault ───
fetch_api_key() {
  python3 -W ignore -c "
import boto3, sys, warnings
warnings.filterwarnings('ignore')

from botocore.config import Config

config = Config(connect_timeout=5, read_timeout=10, retries={'max_attempts': 2})
client = boto3.client('bedrock-agentcore', region_name='${AWS_DEFAULT_REGION}', config=config)

try:
    token = client.get_workload_access_token(workloadName='${WORKLOAD_NAME}')['workloadAccessToken']
    key = client.get_resource_api_key(
        workloadIdentityToken=token,
        resourceCredentialProviderName='${CREDENTIAL_PROVIDER}'
    )['apiKey']
    print(key, end='')
except Exception as e:
    print(f'[identity] Failed to fetch key: {e}', file=sys.stderr)
"
}

echo "[auth] Fetching KIRO_API_KEY from AgentCore Identity Token Vault..."
KIRO_API_KEY="$(fetch_api_key)"
export KIRO_API_KEY

if [ -n "$KIRO_API_KEY" ]; then
  echo "[auth] KIRO_API_KEY retrieved successfully (Pro+ headless mode)"
else
  echo "[auth] WARNING: Could not retrieve KIRO_API_KEY from Token Vault"
  echo "[auth] Falling back to device-flow login..."
fi

# ── Parse --model flag ───────────────────────────────────────
MODEL="auto"
REMAINING_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --model)
      MODEL="$2"
      shift 2
      ;;
    *)
      REMAINING_ARGS+=("$1")
      shift
      ;;
  esac
done
set -- "${REMAINING_ARGS[@]}"

mkdir -p "$HOME/.kiro/settings"
cat > "$HOME/.kiro/settings/cli.json" <<EOF
{
  "chat.defaultModel": "${MODEL}"
}
EOF

# ── Determine the action ─────────────────────────────────────
ACTION="${1:-interactive}"
shift 2>/dev/null || true
PROMPT="$*"

cd "$HOME"

# ── Login flow (explicit or fallback) ────────────────────────
if [ "$ACTION" = "login" ] || [ -z "$KIRO_API_KEY" ]; then
  echo ""
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  echo "  Starting device-flow login..."
  echo "  A URL and code will appear. Open the URL in your browser."
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  echo ""
  exec kiro-cli login --use-device-flow
fi

# ── GitHub credentials ───────────────────────────────────────
# git fetches the PAT from Token Vault on demand through
# /app/git-credential-tokenvault (set system-wide in the Dockerfile), so the
# token is never written to disk. Remove a file left by older images.
rm -f "$HOME/.git-credentials"
GH_TOKEN_CHECK="$(printf 'host=github.com\nprotocol=https\n' | /app/git-credential-tokenvault get | sed -n 's/^password=//p')"
if [ -n "$GH_TOKEN_CHECK" ]; then
  echo "[github] Token Vault credential helper ready for ${GITHUB_USERNAME:-x-access-token}"
  # Fine-grained PATs report their expiry in a response header. The token goes to
  # curl on stdin (-K -), so it never appears in the process list.
  GH_EXPIRES="$(printf 'header = "Authorization: Bearer %s"\n' "$GH_TOKEN_CHECK" \
    | curl -s -m 10 -o /dev/null -D - -K - https://api.github.com/user \
    | sed -n 's/^github-authentication-token-expiration: *//Ip' | tr -d '\r')"
  if [ -n "$GH_EXPIRES" ] && GH_EXPIRES_TS="$(date -d "$GH_EXPIRES" +%s 2>/dev/null)"; then
    GH_DAYS_LEFT=$(( (GH_EXPIRES_TS - $(date +%s)) / 86400 ))
    if [ "$GH_DAYS_LEFT" -lt 14 ]; then
      echo "[github] WARNING: GitHub token expires in ${GH_DAYS_LEFT} days (${GH_EXPIRES}). Rotate it with setup-secrets.ps1."
    else
      echo "[github] GitHub token expires ${GH_EXPIRES} (${GH_DAYS_LEFT} days)"
    fi
  fi
else
  echo "[github] WARNING: Could not retrieve GitHub PAT from Token Vault"
fi
unset GH_TOKEN_CHECK

# ── Launch kiro-cli ──────────────────────────────────────────
case "$ACTION" in
  interactive)
    exec kiro-cli
    ;;
  chat)
    exec kiro-cli chat --no-interactive --trust-all-tools "$PROMPT"
    ;;
  resume)
    # Continue the most recent conversation in $HOME on this microVM.
    exec kiro-cli chat --resume --no-interactive --trust-all-tools "$PROMPT"
    ;;
  *)
    exec kiro-cli "$ACTION" "$PROMPT"
    ;;
esac
