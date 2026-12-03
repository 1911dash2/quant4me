#!/usr/bin/env bash
set -euo pipefail

export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WEB_DIR="${ROOT_DIR}/web"

cd "$WEB_DIR"

if [ ! -d "node_modules" ]; then
  echo "Installing frontend dependencies in web/ ..."
  npm install
fi

echo "Building React + ECharts frontend into src/quant4me/api/static/ ..."
npm run build
