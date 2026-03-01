#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PID_FILE="$ROOT_DIR/.runtime/run/b-nanobot-gateway.pid"
if [[ ! -f "$PID_FILE" ]]; then
  echo "[b-nanobots-check] gateway is not started yet. Run: bash deploy/run_dev.sh"
  exit 0
fi

bash deploy/b_nanobot_core_deploy.sh status
bash deploy/b_nanobot_core_deploy.sh health || true
