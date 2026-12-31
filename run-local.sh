#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
python="${RAAI_PYTHON:-${XDG_DATA_HOME:-$HOME/.local/share}/raai-agent/venv/bin/python}"
if [[ ! -x "$python" ]]; then
    uv venv --python 3.12 "$(dirname "$(dirname "$python")")"
    uv pip sync --python "$python" requirements.lock
fi
if [[ ! -f frontend/dist/index.html ]] || find frontend/src -type f -newer frontend/dist/index.html -print -quit | grep -q .; then
    npm --prefix frontend ci
    npm --prefix frontend run build
fi
exec bash scripts/start-linux.sh "$@"
