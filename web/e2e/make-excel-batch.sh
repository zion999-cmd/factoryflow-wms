#!/usr/bin/env bash
# Build a real .xlsx batch for the Designer acceptance run (P0006.2 C).
#
# 320 new locations + 320 updates of existing ones, so the run can prove that the *whole* file
# is applied and not just the first page of a preview. `--bad` adds one illegal row and the
# whole batch must then be refused.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export FFWMS_DATABASE_URL="${FFWMS_E2E_DATABASE_URL:-postgresql+psycopg://factoryflow:factoryflow@localhost:5433/factoryflow_e2e}"
mkdir -p "${ROOT}/tmp"
cd "${ROOT}/backend"
WAREHOUSE="${1:-DSN-WH}"
shift || true
SUFFIX=""
OUT_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --bad) SUFFIX="-bad"; OUT_ARGS+=("--bad") ;;
    *) OUT_ARGS+=("$arg") ;;
  esac
done
PYTHONPATH=src:. .venv/bin/python "${ROOT}/tools/wms-ops/make_excel_batch.py" \
  --warehouse "${WAREHOUSE}" --out "${ROOT}/tmp/designer-batch${SUFFIX}.xlsx" "${OUT_ARGS[@]+"${OUT_ARGS[@]}"}"
