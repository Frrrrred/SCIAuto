#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

PYTHON_BIN="${SCIAUTO_PYTHON:-python3}"

if [[ -n "${SCIAUTO_INTERNAL_RPC_SECRET_FILE:-}" ]]; then
  "${PYTHON_BIN}" -B -c "import os; from docker.sandbox_runner import ensure_shared_secret; ensure_shared_secret(os.environ['SCIAUTO_INTERNAL_RPC_SECRET_FILE'])" || true
fi

if [[ "${1:-}" == "verify" ]]; then
  shift
  exec "${PYTHON_BIN}" -B frontend/renderer.py verify "$@"
fi

if [[ "${1:-}" == "python3" || "${1:-}" == "python" ]]; then
  exec "$@"
fi

exec "${PYTHON_BIN}" -B frontend/local_server.py "$@"
