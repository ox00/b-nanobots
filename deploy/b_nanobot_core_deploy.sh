#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REAL_HOME="${REAL_HOME:-$HOME}"

VENV_DIR="${VENV_DIR:-$ROOT_DIR/.venv}"
RUNTIME_HOME="${RUNTIME_HOME:-$ROOT_DIR/.runtime/home}"
ISOLATED_NANOBOT_HOME="$RUNTIME_HOME/.nanobot"
CONFIG_PATH="$ISOLATED_NANOBOT_HOME/config.json"
GATEWAY_PORT="${GATEWAY_PORT:-28790}"
RUN_DIR="${RUN_DIR:-$ROOT_DIR/.runtime/run}"
LOG_DIR="${LOG_DIR:-$ROOT_DIR/.runtime/logs}"
PID_FILE="${PID_FILE:-$RUN_DIR/b-nanobot-gateway.pid}"
LOG_FILE="${LOG_FILE:-$LOG_DIR/b-nanobot-gateway.log}"
TAIL_LINES="${TAIL_LINES:-120}"
GATEWAY_TAG="${GATEWAY_TAG:-b-nanobot}"

log() {
  echo "[b-nanobot-deploy] $*"
}

pick_python() {
  if command -v python3.11 >/dev/null 2>&1; then
    echo "python3.11"
    return
  fi
  if command -v python3 >/dev/null 2>&1; then
    echo "python3"
    return
  fi
  log "ERROR: python3 not found"
  exit 1
}

ensure_runtime_home() {
  local py_bin
  py_bin="$(pick_python)"
  local status_token
  status_token="$("$py_bin" - <<'PY'
import secrets
print(secrets.token_hex(16))
PY
)"

  mkdir -p "$ISOLATED_NANOBOT_HOME" "$ISOLATED_NANOBOT_HOME/workspace" "$ISOLATED_NANOBOT_HOME/cron"
  mkdir -p "$RUN_DIR" "$LOG_DIR"

  if [[ -f "$CONFIG_PATH" ]]; then
    ensure_status_token
    log "Using existing isolated config: $CONFIG_PATH"
    return
  fi

  if [[ -f "$REAL_HOME/.nanobot/config.json" ]]; then
    cp "$REAL_HOME/.nanobot/config.json" "$CONFIG_PATH"
    ensure_status_token
    log "Copied base config from $REAL_HOME/.nanobot/config.json"
    return
  fi

  cat >"$CONFIG_PATH" <<JSON
{
  "agents": {
    "defaults": {
      "workspace": "~/.nanobot/workspace",
      "model": "gemini-3-pro-preview",
      "maxToolIterations": 20
    }
  },
  "providers": {
    "vllm": {
      "apiBase": "http://127.0.0.1:8000/v1",
      "apiKey": "EMPTY"
    }
  },
  "channels": {
    "telegram": {
      "enabled": false
    },
    "whatsapp": {
      "enabled": false,
      "bridgeUrl": "ws://localhost:3001"
    }
  },
  "gateway": {
    "host": "0.0.0.0",
    "port": 18790,
    "statusToken": "${status_token}"
  },
  "taskops": {
    "enabled": true,
    "dispatchIntervalS": 120,
    "boardRefreshIntervalS": 3600,
    "maxBotTasksPerTick": 1,
    "humanNotify": {
      "enabled": false,
      "channel": "telegram",
      "to": "",
      "intervalS": 300,
      "renotifyAfterS": 14400
    }
  },
  "authGate": {
    "enabled": true,
    "highRiskTools": ["exec"],
    "approvalTtlS": 1800,
    "execPolicy": {
      "mode": "balanced",
      "safePrefixes": [
        "echo",
        "ping",
        "ls",
        "pwd",
        "whoami",
        "date",
        "uname",
        "id",
        "git status",
        "git log",
        "git diff",
        "git branch"
      ],
      "denyPatterns": [
        "(^|\\s)sudo(\\s|$)",
        "(^|\\s)rm(\\s|$)",
        "(^|\\s)mv(\\s|$)",
        "(^|\\s)chmod(\\s|$)",
        "(^|\\s)chown(\\s|$)",
        "(^|\\s)kill(\\s|$)",
        "(^|\\s)pkill(\\s|$)",
        "(^|\\s)shutdown(\\s|$)",
        "(^|\\s)reboot(\\s|$)",
        "(^|\\s)launchctl(\\s|$)",
        "(^|\\s)systemctl(\\s|$)"
      ]
    },
    "notify": {
      "enabled": false,
      "channel": "telegram",
      "to": ""
    },
    "approvers": {
      "enabled": false,
      "allowFrom": []
    },
    "resume": {
      "enabled": true
    },
    "revokeDenyTtlS": 120
  }
}
JSON
  ensure_status_token
  log "Created default isolated config: $CONFIG_PATH"
}

ensure_status_token() {
  if [[ ! -f "$CONFIG_PATH" ]]; then
    return
  fi

  local py_bin
  py_bin="$(pick_python)"
  local result
  result="$("$py_bin" - <<PY
import json
import secrets
from pathlib import Path

path = Path("$CONFIG_PATH")
data = json.loads(path.read_text(encoding="utf-8"))

gateway = data.get("gateway")
if not isinstance(gateway, dict):
    gateway = {}
    data["gateway"] = gateway

token = str(gateway.get("statusToken") or gateway.get("status_token") or "").strip()
if token:
    print("existing")
    raise SystemExit(0)

gateway["statusToken"] = secrets.token_hex(16)
path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("generated")
PY
)"
  if [[ "$result" == "generated" ]]; then
    log "Generated gateway.statusToken in $CONFIG_PATH"
  fi
}

install_project() {
  local py_bin
  py_bin="$(pick_python)"

  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    log "Creating virtualenv: $VENV_DIR"
    "$py_bin" -m venv "$VENV_DIR"
  fi

  log "Installing b-nanobot into virtualenv"
  "$VENV_DIR/bin/python" -m pip install --upgrade pip setuptools wheel
  "$VENV_DIR/bin/python" -m pip install -e "$ROOT_DIR"
}

is_target_gateway_pid() {
  local pid="${1:-}"
  if [[ -z "$pid" || ! "$pid" =~ ^[0-9]+$ ]]; then
    return 1
  fi
  if ! kill -0 "$pid" >/dev/null 2>&1; then
    return 1
  fi

  local cmdline
  cmdline="$(
    ps eww -p "$pid" -o command= 2>/dev/null \
      || ps -p "$pid" -o command= 2>/dev/null \
      || true
  )"
  if [[ -z "$cmdline" ]]; then
    return 1
  fi
  if [[ "$cmdline" != *"nanobot.cli.commands gateway"* ]]; then
    return 1
  fi
  if [[ "$cmdline" == *"$VENV_DIR/bin/python"* ]]; then
    return 0
  fi
  if [[ "$cmdline" == *"$ROOT_DIR"* ]]; then
    return 0
  fi
  if [[ "$cmdline" == *"B_NANOBOT_GATEWAY_TAG=$GATEWAY_TAG"* ]]; then
    return 0
  fi
  return 1
}

list_gateway_pids() {
  local seen=""
  local pid

  if command -v pgrep >/dev/null 2>&1; then
    for pid in $(pgrep -f "nanobot.cli.commands gateway" 2>/dev/null || true); do
      if is_target_gateway_pid "$pid"; then
        case " $seen " in
          *" $pid "*) ;;
          *)
            seen="$seen $pid"
            echo "$pid"
            ;;
        esac
      fi
    done
  fi

  if [[ -f "$PID_FILE" ]]; then
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if is_target_gateway_pid "$pid"; then
      case " $seen " in
        *" $pid "*) ;;
        *)
          echo "$pid"
          ;;
      esac
    fi
  fi
}

sync_gateway_pid_file() {
  local pids
  pids="$(list_gateway_pids || true)"
  if [[ -z "$pids" ]]; then
    rm -f "$PID_FILE"
    return 1
  fi

  local first_pid
  first_pid="$(printf "%s\n" "$pids" | head -n 1)"
  echo "$first_pid" >"$PID_FILE"

  local count
  count="$(printf "%s\n" "$pids" | awk 'NF{c++} END{print c+0}')"
  if [[ "$count" -gt 1 ]]; then
    log "Warning: detected multiple b-nanobot gateway processes: $(printf "%s " $pids)"
  fi
  return 0
}

is_gateway_running() {
  sync_gateway_pid_file
}

read_status_token() {
  if [[ -n "${STATUS_TOKEN:-}" ]]; then
    echo "$STATUS_TOKEN"
    return
  fi
  if [[ ! -f "$CONFIG_PATH" ]]; then
    echo ""
    return
  fi

  local py_bin
  py_bin="$(pick_python)"
  "$py_bin" - <<PY
import json
from pathlib import Path

path = Path("$CONFIG_PATH")
if not path.exists():
    print("")
    raise SystemExit(0)

data = json.loads(path.read_text(encoding="utf-8"))
gateway = data.get("gateway", {}) if isinstance(data, dict) else {}
print((gateway.get("statusToken") or gateway.get("status_token") or "").strip())
PY
}

start_gateway() {
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    log "ERROR: virtualenv not found, run: $0 deploy"
    exit 1
  fi

  ensure_runtime_home
  sync_gateway_pid_file >/dev/null 2>&1 || true
  if is_gateway_running; then
    log "Gateway already running (pid=$(cat "$PID_FILE"))"
    exit 1
  fi

  log "Starting gateway with isolated HOME: $RUNTIME_HOME"
  log "Status API port: $GATEWAY_PORT"
  log "Log file: $LOG_FILE"

  env HOME="$RUNTIME_HOME" B_NANOBOT_GATEWAY_TAG="$GATEWAY_TAG" \
    "$VENV_DIR/bin/python" -m nanobot.cli.commands gateway --port "$GATEWAY_PORT" "$@" \
    >>"$LOG_FILE" 2>&1 &
  local pid=$!
  echo "$pid" >"$PID_FILE"

  local i
  for i in $(seq 1 6); do
    if ! kill -0 "$pid" >/dev/null 2>&1; then
      log "ERROR: gateway failed to start; tail logs:"
      tail -n 80 "$LOG_FILE" || true
      rm -f "$PID_FILE"
      exit 1
    fi
    sleep 0.5
  done

  log "Gateway started (pid=$pid)"
}

stop_gateway() {
  local pids
  pids="$(list_gateway_pids || true)"
  if [[ -z "$pids" ]]; then
    log "Gateway is not running"
    rm -f "$PID_FILE"
    return 0
  fi

  local pid
  for pid in $pids; do
    log "Stopping gateway (pid=$pid)"
    kill "$pid" >/dev/null 2>&1 || true
  done

  local i
  for i in $(seq 1 20); do
    local alive=""
    for pid in $pids; do
      if is_target_gateway_pid "$pid"; then
        alive="$alive $pid"
      fi
    done
    if [[ -z "$alive" ]]; then
      rm -f "$PID_FILE"
      log "Gateway stopped"
      return 0
    fi
    sleep 0.5
  done

  log "Graceful stop timed out, force killing: $(printf "%s " $pids)"
  for pid in $pids; do
    kill -9 "$pid" >/dev/null 2>&1 || true
  done
  rm -f "$PID_FILE"
  log "Gateway stopped (force)"
}

restart_gateway() {
  stop_gateway
  start_gateway "$@"
}

health_gateway() {
  local url
  url="http://127.0.0.1:${GATEWAY_PORT}/health"
  local token
  token="$(read_status_token)"

  if command -v curl >/dev/null 2>&1; then
    if [[ -n "$token" ]]; then
      curl -fsS -H "X-Status-Token: $token" "$url"
    else
      curl -fsS "$url"
    fi
    echo
    return
  fi

  local py_bin
  py_bin="$(pick_python)"
  "$py_bin" - <<PY
import json
import urllib.request

url = "$url"
token = """$token""".strip()
req = urllib.request.Request(url)
if token:
    req.add_header("X-Status-Token", token)
with urllib.request.urlopen(req, timeout=5) as resp:
    body = resp.read().decode("utf-8", errors="replace")
print(body)
PY
}

logs_gateway() {
  if [[ ! -f "$LOG_FILE" ]]; then
    log "No log file yet: $LOG_FILE"
    exit 1
  fi
  tail -n "$TAIL_LINES" -f "$LOG_FILE"
}

show_status() {
  log "root: $ROOT_DIR"
  log "venv: $VENV_DIR"
  log "runtime_home: $RUNTIME_HOME"
  log "config: $CONFIG_PATH"
  log "gateway_port: $GATEWAY_PORT"
  log "pid_file: $PID_FILE"
  log "log_file: $LOG_FILE"
  if is_gateway_running; then
    log "gateway: running (pid=$(cat "$PID_FILE"))"
  else
    log "gateway: stopped"
  fi
}

usage() {
  cat <<EOF
Usage: $(basename "$0") [deploy|start|stop|restart|logs|health|status]

Commands:
  deploy   Create isolated runtime home + install project into venv
  start    Start gateway in background with isolated HOME and status port
  stop     Stop gateway process
  restart  Restart gateway process
  logs     Tail gateway logs
  health   Check gateway /health
  status   Print current deploy/runtime paths
EOF
}

cmd="${1:-deploy}"
case "$cmd" in
  deploy)
    ensure_runtime_home
    install_project
    show_status
    ;;
  start)
    shift
    start_gateway "$@"
    ;;
  stop)
    stop_gateway
    ;;
  restart)
    shift
    restart_gateway "$@"
    ;;
  logs)
    logs_gateway
    ;;
  health)
    health_gateway
    ;;
  status)
    show_status
    ;;
  *)
    usage
    exit 1
    ;;
esac
