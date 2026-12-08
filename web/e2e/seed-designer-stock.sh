#!/usr/bin/env bash
# Put real stock into a Designer-created location (P0006.2 acceptance G/F).
#
# Inbound *screens* are P0006.3, so the fixture drives the same Core services the API drives
# (order → receipt → putaway → posting). The result is an ordinary business fact, which is why
# the Designer's occupancy view and the putaway recommendation can be asserted on it.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export FFWMS_DATABASE_URL="${FFWMS_E2E_DATABASE_URL:-postgresql+psycopg://factoryflow:factoryflow@localhost:5433/factoryflow_e2e}"
cd "${ROOT}/backend"
PYTHONPATH=src:. .venv/bin/python "${ROOT}/tools/wms-ops/seed_location_stock.py" \
  --warehouse "${1:-DSN-WH}" --location "${2:?location code}" --qty "${3:-1}"
