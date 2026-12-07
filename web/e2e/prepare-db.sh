#!/usr/bin/env bash
# Prepare a clean database for the browser acceptance run (P0006.1).
#
# Creates the E2E database, migrates it to head and bootstraps the two accounts the approval
# flow needs (a requester and an *independent* approver). Nothing here is random data: the
# browser creates the business master data itself.
set -euo pipefail

DB_NAME="${FFWMS_E2E_DB:-factoryflow_e2e}"
PGHOST="${FFWMS_PGHOST:-localhost}"
PGPORT="${FFWMS_PGPORT:-5433}"
PGUSER="${FFWMS_PGUSER:-factoryflow}"
export FFWMS_DATABASE_URL="postgresql+psycopg://${PGUSER}:${FFWMS_PGPASSWORD:-factoryflow}@${PGHOST}:${PGPORT}/${DB_NAME}"
export FFWMS_TEST_DATABASE_URL="${FFWMS_DATABASE_URL}"
export FFWMS_BOOTSTRAP_PASSWORD="${FFWMS_E2E_PASSWORD:-e2e-password-123}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT}/backend"

.venv/bin/python - <<'PY'
import os
from sqlalchemy import create_engine, text

name = os.environ["FFWMS_DATABASE_URL"].rsplit("/", 1)[-1]
admin_url = os.environ["FFWMS_DATABASE_URL"].rsplit("/", 1)[0] + "/postgres"
engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    conn.execute(text(f'CREATE DATABASE "{name}"'))
engine.dispose()
PY

.venv/bin/alembic upgrade head
PYTHONPATH=src:. .venv/bin/python ../tools/wms-ops/bootstrap_admin.py
