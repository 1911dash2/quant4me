#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

HOST="${QUANT4ME_HOST:-dual}"
PORT="${QUANT4ME_PORT:-8000}"
RELOAD="${QUANT4ME_RELOAD:-1}"

if [ ! -x ".venv/bin/quant4me" ]; then
  echo "Error: .venv/bin/quant4me not found."
  exit 1
fi

WSL_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"

echo "Starting quant4me Web Dashboard (dual-stack ${HOST}:${PORT}, auto-reload=${RELOAD}):"
echo "  - http://localhost:${PORT}"
echo "  - http://127.0.0.1:${PORT}"
if [ -n "$WSL_IP" ]; then
  echo "  - http://${WSL_IP}:${PORT}"
fi

RELOAD_FLAG=""
case "$RELOAD" in
  1|true|yes|on|TRUE|YES|ON)
    RELOAD_FLAG="--reload"
    ;;
esac

if [ -n "$RELOAD_FLAG" ]; then
  exec .venv/bin/quant4me serve --host "$HOST" --port "$PORT" "$RELOAD_FLAG"
else
  exec .venv/bin/quant4me serve --host "$HOST" --port "$PORT"
fi
