#!/usr/bin/env bash
# Arrange real stock for the acceptance run, after the UI has created the master data.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export FFWMS_DATABASE_URL="${FFWMS_E2E_DATABASE_URL:-postgresql+psycopg://factoryflow:factoryflow@localhost:5433/factoryflow_e2e}"
cd "${ROOT}/backend"
PYTHONPATH=src:. .venv/bin/python ../tools/wms-ops/e2e_seed_stock.py \
  --warehouse "${1:-E2E-WH}" --sku "${2:-E2E-SKU}" --location "${3:-E2E-BIN}" --qty "${4:-10}"
