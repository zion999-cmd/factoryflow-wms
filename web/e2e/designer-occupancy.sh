#!/usr/bin/env bash
# Sum the on-hand quantity the Designer's occupancy view reports for one warehouse.
# Used by the browser acceptance run so the assertion comes from the product's own read path.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export FFWMS_DATABASE_URL="${FFWMS_E2E_DATABASE_URL:-postgresql+psycopg://factoryflow:factoryflow@localhost:5433/factoryflow_e2e}"
cd "${ROOT}/backend"
PYTHONPATH=src:. .venv/bin/python "${ROOT}/tools/wms-ops/occupancy_total.py" \
  --warehouse "${1:-DSN-WH}"
