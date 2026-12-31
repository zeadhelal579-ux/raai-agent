#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project="$PWD"
python="${RAAI_PYTHON:-${XDG_DATA_HOME:-$HOME/.local/share}/raai-agent/venv/bin/python}"
port="${RAAI_PORT:-8775}"

if [[ ${1:-} == --library-only ]]; then
    export RAAI_LIBRARY_ONLY=1
    shift
fi
if (( $# )); then
    echo "Usage: bash scripts/start-linux.sh [--library-only]" >&2
    exit 2
fi
if [[ ! -x "$python" ]]; then
    echo "Set up the Linux Python environment as shown in README.md." >&2
    exit 1
fi
if [[ ! -f frontend/dist/index.html ]]; then
    echo "Build the frontend as shown in README.md." >&2
    exit 1
fi
if [[ ! $port =~ ^[1-9][0-9]{3,4}$ ]] || (( port < 1024 || port > 65535 || port == 11445 )); then
    echo "RAAI_PORT must be an available port between 1024 and 65535, other than 11445." >&2
    exit 2
fi

scratch="$project/.scratch/linux"
mkdir -p -- "$scratch/tmp"
export PYTHONPATH="$project/backend" PYTHONNOUSERSITE=1 TMPDIR="$scratch/tmp"
export RAAI_PORT="$port" RAAI_RUNTIME_URL="http://127.0.0.1:11445"
export RAAI_COMPUTE_MODE=cpu
url="http://127.0.0.1:$port"

children=()
cleanup() {
    if (( ${#children[@]} )); then
        kill "${children[@]}" 2>/dev/null || true
        wait "${children[@]}" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

assert_port_free() {
    "$python" -c 'import socket, sys
port = int(sys.argv[1])
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(1)
    except OSError as error:
        sys.exit(f"Cannot listen on 127.0.0.1:{port}: {error.strerror}")' "$1"
}

wait_for_health() {
    local pid="$1" endpoint="$2" log="$3"
    for ((attempt=0; attempt<30; attempt++)); do
        kill -0 "$pid" 2>/dev/null || break
        if curl -fsS --max-time 1 "$endpoint" >/dev/null 2>&1; then
            return 0
        fi
        sleep 0.5
    done
    echo "Startup failed. Check $log." >&2
    return 1
}

assert_port_free "$port"
if [[ ${RAAI_LIBRARY_ONLY:-0} != 1 ]]; then
    if ! command -v ollama >/dev/null; then
        echo "Install Ollama or start with --library-only." >&2
        exit 1
    fi
    assert_port_free 11445
    ollama_home="$scratch/ollama-home"
    mkdir -p -- "$ollama_home" "$project/.scratch/runtime/models"
    HOME="$ollama_home" OLLAMA_HOST="127.0.0.1:11445" OLLAMA_MODELS="$project/.scratch/runtime/models" \
        OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 \
        CUDA_VISIBLE_DEVICES=-1 OLLAMA_VULKAN=0 ollama serve >"$scratch/ollama.log" 2>&1 &
    children+=("$!")
    wait_for_health "$!" "$RAAI_RUNTIME_URL/api/version" "$scratch/ollama.log"
fi

secret=$("$python" -c 'import secrets; print(secrets.token_urlsafe(32))')
RAAI_LAUNCH_SECRET="$secret" "$python" -m uvicorn raai.api:create_app --factory \
    --host 127.0.0.1 --port "$port" --no-access-log >"$scratch/api.log" 2>&1 &
children+=("$!")
wait_for_health "$!" "$url/health" "$scratch/api.log"
"$python" -m raai.worker >"$scratch/worker.log" 2>&1 &
children+=("$!")

printf 'RAAI workspace  %s\nLaunch code     %s\nPress Ctrl+C to stop.\n' "$url" "$secret"
wait -n "${children[@]}" || true
echo "A workspace process exited. Check the logs in $scratch." >&2
exit 1
