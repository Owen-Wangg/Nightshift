#!/usr/bin/env bash
# Regenerate docs/media/office-*.png and docs/media/ns-help.svg from a checkout, with no AWS.
# Needs: uv, python3, curl, playwright-cli with Chromium. Every office picture shows generated DEMO DATA.
#   bash tools/make_demo_assets.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/docs/media"
PORT="${DEMO_PORT:-8765}"
SESSION="demo-assets-$$"
cd "$ROOT/ns"

# 1. ns --help, from the real argparse output
uv run ns --help | python3 "$ROOT/tools/term2svg.py" --title "ns --help" --max-lines 46 > "$OUT/ns-help.svg"

# 2. office screenshots from the stub-backed server
uv run python "$ROOT/tools/serve_office_demo.py" --port "$PORT" > /dev/null &
SRV=$!
cleanup() { playwright-cli "-s=$SESSION" close >/dev/null 2>&1 || true; kill "$SRV" 2>/dev/null || true; }
trap cleanup EXIT
for _ in $(seq 1 50); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/" || true)"
  [ -n "$code" ] && [ "$code" != "000" ] && break
  sleep 0.2
done

BASE="http://127.0.0.1:$PORT/?token=demo&demo=1"
playwright-cli "-s=$SESSION" open --browser=chromium "about:blank" >/dev/null
playwright-cli "-s=$SESSION" resize 1280 720 >/dev/null
shot() {  # file name, query/hash suffix
  playwright-cli "-s=$SESSION" goto "$BASE$2" >/dev/null
  playwright-cli "-s=$SESSION" reload >/dev/null
  sleep 3  # let the page draw and the jobs walk to their places
  playwright-cli "-s=$SESSION" screenshot "--filename=$OUT/$1" >/dev/null
}
shot office-n0.png "&n=0"
shot office-n12.png "&n=12"
shot office-n30.png "&n=30"
shot office-health-aws.png "&n=12#health=aws"
shot office-health-session.png "&n=12#health=session"
cp "$OUT/office-n30.png" "$OUT/office-demo.png"
echo "wrote $OUT/office-*.png and $OUT/ns-help.svg (demo data)"
