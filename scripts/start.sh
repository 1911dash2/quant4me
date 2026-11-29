#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

HOST="${QUANT4ME_HOST:-0.0.0.0}"
PORT="${QUANT4ME_PORT:-8000}"

if [ ! -x ".venv/bin/quant4me" ]; then
  echo "Error: .venv/bin/quant4me not found."
  exit 1
fi

echo "Starting quant4me Web Dashboard at http://localhost:${PORT}"
exec .venv/bin/quant4me serve --host "$HOST" --port "$PORT"
