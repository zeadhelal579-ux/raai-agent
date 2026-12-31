#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
python="${RAAI_PYTHON:-${XDG_DATA_HOME:-$HOME/.local/share}/raai-agent/venv/bin/python}"
export PYTHONPATH="$PWD/backend" PYTHONNOUSERSITE=1
exec "$python" tests/e2e_server.py
