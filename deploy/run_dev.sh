#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
if [[ ! -x .venv/bin/python ]]; then
  echo "missing .venv; run deploy/bootstrap.sh first" >&2
  exit 1
fi
bash deploy/b_nanobot_core_deploy.sh start
