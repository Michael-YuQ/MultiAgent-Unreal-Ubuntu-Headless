#!/bin/bash
# MultiAgent Ubuntu headless stack launcher.
# Starts the Python dashboard backend and launches Unreal in headless mode.

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"
PROJECT_FILE="${PROJECT_ROOT}/unreal_project/MultiAgent.uproject"
CONFIG_PATH="${PROJECT_ROOT}/config/simulation.json"
LOG_DIR="${PROJECT_ROOT}/logs"

UE5_ROOT="${UE5_ROOT:-/home/ubuntu/UnrealEngine-5.7.2-release}"
BACKEND_HOST="0.0.0.0"
BACKEND_PORT="8081"
WORLD_STATE_POLL_INTERVAL="1.0"
SKIP_BUILD=false
REBUILD=false
BACKEND_ONLY=false
UE_EXTRA_ARGS=()

show_help() {
    cat <<EOF
Usage: ./ubuntu_headless_stack.sh [options] [-- extra Unreal args]

Options:
  --ue-root <path>             Override UE5_ROOT
  --backend-host <host>        Backend bind host (default: 0.0.0.0)
  --backend-port <port>        Backend bind port (default: 8081)
  --world-state-poll <sec>     Dashboard world_state poll interval (default: 1.0)
  --skip-build                 Skip UE build
  -r, --rebuild                Clean Intermediate/Binaries before build
  --backend-only               Start dashboard backend only
  -h, --help                   Show this help

Examples:
  ./ubuntu_headless_stack.sh
  ./ubuntu_headless_stack.sh --skip-build
  ./ubuntu_headless_stack.sh --backend-port 18081
  ./ubuntu_headless_stack.sh -- --ExecCmds="stat fps"
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --ue-root)
            UE5_ROOT="$2"
            shift 2
            ;;
        --backend-host)
            BACKEND_HOST="$2"
            shift 2
            ;;
        --backend-port)
            BACKEND_PORT="$2"
            shift 2
            ;;
        --world-state-poll)
            WORLD_STATE_POLL_INTERVAL="$2"
            shift 2
            ;;
        --skip-build)
            SKIP_BUILD=true
            shift
            ;;
        -r|--rebuild)
            REBUILD=true
            shift
            ;;
        --backend-only)
            BACKEND_ONLY=true
            shift
            ;;
        -h|--help)
            show_help
            exit 0
            ;;
        --)
            shift
            UE_EXTRA_ARGS=("$@")
            break
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            show_help
            exit 1
            ;;
    esac
done

if [[ ! -f "$PROJECT_FILE" ]]; then
    echo -e "${RED}Project file not found: $PROJECT_FILE${NC}"
    exit 1
fi

mkdir -p "$LOG_DIR"

BUILD_SCRIPT="${UE5_ROOT}/Engine/Build/BatchFiles/Linux/Build.sh"
EDITOR_BIN="${UE5_ROOT}/Engine/Binaries/Linux/UnrealEditor"

resolve_map_path() {
    python3 - "$CONFIG_PATH" "$PROJECT_ROOT/config/maps" <<'PY'
import json
import sys
from pathlib import Path

simulation_path = Path(sys.argv[1])
maps_dir = Path(sys.argv[2])

simulation = json.loads(simulation_path.read_text(encoding='utf-8'))
map_type = simulation.get('simulation', {}).get('map_type', 'Downtown')
map_path = maps_dir / f'{map_type}.json'
if not map_path.is_file():
    print('')
    raise SystemExit(0)

map_config = json.loads(map_path.read_text(encoding='utf-8'))
print(map_config.get('map_info', {}).get('map_path', ''))
PY
}

resolve_ue_http_port() {
    python3 - "$CONFIG_PATH" <<'PY'
import json
import sys
from pathlib import Path

config_path = Path(sys.argv[1])
simulation = json.loads(config_path.read_text(encoding='utf-8'))
print(simulation.get('server', {}).get('local_server_port', 8080))
PY
}

DEFAULT_MAP="$(resolve_map_path)"
UE_HTTP_PORT="$(resolve_ue_http_port)"
UE_HTTP_BASE="http://127.0.0.1:${UE_HTTP_PORT}"

cleanup() {
    if [[ -n "${BACKEND_PID:-}" ]]; then
        kill "${BACKEND_PID}" >/dev/null 2>&1 || true
    fi
}

trap cleanup EXIT

if [[ "$REBUILD" == true ]]; then
    echo -e "${YELLOW}Cleaning Intermediate/Binaries...${NC}"
    rm -rf "${PROJECT_ROOT}/unreal_project/Intermediate"
    rm -rf "${PROJECT_ROOT}/unreal_project/Binaries"
fi

if [[ "$BACKEND_ONLY" == false && "$SKIP_BUILD" == false ]]; then
    if [[ ! -f "$BUILD_SCRIPT" ]]; then
        echo -e "${RED}UE build script not found: $BUILD_SCRIPT${NC}"
        exit 1
    fi
    if [[ ! -x "$EDITOR_BIN" ]]; then
        echo -e "${RED}UnrealEditor not found or not executable: $EDITOR_BIN${NC}"
        exit 1
    fi

    echo -e "${GREEN}Building MultiAgentEditor for Linux...${NC}"
    "$BUILD_SCRIPT" MultiAgentEditor Linux Development \
        -Project="$PROJECT_FILE" \
        -WaitMutex
fi

echo -e "${GREEN}Starting dashboard backend...${NC}"
python3 "${PROJECT_ROOT}/scripts/mock_backend.py" \
    --host "$BACKEND_HOST" \
    --port "$BACKEND_PORT" \
    --ue-http-base "$UE_HTTP_BASE" \
    --world-state-poll-interval "$WORLD_STATE_POLL_INTERVAL" \
    > "${LOG_DIR}/headless_backend.log" 2>&1 &
BACKEND_PID=$!

sleep 1

echo -e "${GREEN}Dashboard:${NC} http://localhost:${BACKEND_PORT}"
echo -e "${GREEN}Console:${NC}   http://localhost:${BACKEND_PORT}/console"
echo -e "${GREEN}UE HTTP:${NC}   ${UE_HTTP_BASE}/api/world_state?category=robot"
echo -e "${GREEN}Backend log:${NC} ${LOG_DIR}/headless_backend.log"

if [[ "$BACKEND_ONLY" == true ]]; then
    echo -e "${YELLOW}Backend-only mode enabled. Press Ctrl+C to stop.${NC}"
    wait "$BACKEND_PID"
    exit 0
fi

if [[ ! -x "$EDITOR_BIN" ]]; then
    echo -e "${RED}UnrealEditor not found or not executable: $EDITOR_BIN${NC}"
    exit 1
fi

UE_ARGS=("$PROJECT_FILE")
if [[ -n "$DEFAULT_MAP" ]]; then
    UE_ARGS+=("$DEFAULT_MAP")
fi
UE_ARGS+=(
    -game
    -nullrhi
    -nosound
    -unattended
    -NoSplash
    -stdout
    -FullStdOutLogOutput
)
UE_ARGS+=("${UE_EXTRA_ARGS[@]}")

echo -e "${GREEN}Launching Unreal in headless mode...${NC}"
"$EDITOR_BIN" "${UE_ARGS[@]}"
