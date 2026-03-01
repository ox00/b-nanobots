#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$ROOT_DIR/.venv/bin/python}"

if [[ ! -x "$PYTHON_BIN" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
  else
    echo "[b-nanobot-test] ERROR: python not found"
    exit 1
  fi
fi

echo "[b-nanobot-test] root: $ROOT_DIR"
echo "[b-nanobot-test] python: $PYTHON_BIN"
echo "[b-nanobot-test] running: unittest discover"

(
  cd "$ROOT_DIR"
  "$PYTHON_BIN" -m unittest discover -s tests -v
)
