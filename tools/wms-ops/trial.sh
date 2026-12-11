#!/usr/bin/env bash
# Local trial environment for the product owner (P0006.3 USER ACCEPTANCE PENDING).
#
# One persistent database, one long-running server, nothing rebuilt unless asked for:
#
#   bash tools/wms-ops/trial.sh init          # create the database (if absent) + migrate + accounts
#   bash tools/wms-ops/trial.sh demo          # add the example warehouse through real services
#   bash tools/wms-ops/trial.sh start         # start the product on http://127.0.0.1:8080/app
#   bash tools/wms-ops/trial.sh stop|status|logs
#
# `init` never drops an existing database and never recreates the demo warehouse: trial data
# survives restarts and re-runs. To start over deliberately, remove the volume and run `init`
# again (see docs/help/trial-guide.md).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT}"

DB_NAME="${FFWMS_TRIAL_DB:-factoryflow_trial}"
PGHOST="${FFWMS_PGHOST:-localhost}"
PGPORT="${FFWMS_PGPORT:-5433}"
PGUSER="${FFWMS_PGUSER:-factoryflow}"
PGPASSWORD="${FFWMS_PGPASSWORD:-factoryflow}"
PORT="${FFWMS_TRIAL_PORT:-8090}"
HOST="${FFWMS_TRIAL_HOST:-127.0.0.1}"

# Local trial credentials. They live in an ignored env file so a restart keeps them; they are
# never committed.
ENV_FILE="${ROOT}/.trial.env"
RUN_DIR="${ROOT}/.trial"
PID_FILE="${RUN_DIR}/server.pid"
LOG_FILE="${RUN_DIR}/server.log"

export FFWMS_DATABASE_URL="postgresql+psycopg://${PGUSER}:${PGPASSWORD}@${PGHOST}:${PGPORT}/${DB_NAME}"
export FFWMS_AUTH=database
export FFWMS_ENVIRONMENT=development
export FFWMS_WEB_DIST="${ROOT}/web/dist"

if [[ -f "${ENV_FILE}" ]]; then
  set -a
  # shellcheck disable=SC1090
  . "${ENV_FILE}"
  set +a
fi
export FFWMS_BOOTSTRAP_PASSWORD="${FFWMS_BOOTSTRAP_PASSWORD:-trial-password-123}"

mkdir -p "${RUN_DIR}"

write_env_file() {
  if [[ ! -f "${ENV_FILE}" ]]; then
    cat > "${ENV_FILE}" <<EOF
# Local trial credentials (git-ignored). Edit only if you need to change the trial passwords.
FFWMS_BOOTSTRAP_PASSWORD=${FFWMS_BOOTSTRAP_PASSWORD}
FFWMS_BOOTSTRAP_ADMIN=${FFWMS_BOOTSTRAP_ADMIN:-admin}
FFWMS_BOOTSTRAP_APPROVER=${FFWMS_BOOTSTRAP_APPROVER:-approver}
EOF
    echo "wrote ${ENV_FILE#"${ROOT}/"} (keep it local)"
  fi
}

db_exists() {
  docker exec -i postgres psql -U "${PGUSER}" -d postgres -tAc \
    "select 1 from pg_database where datname='${DB_NAME}'" 2>/dev/null | grep -q 1
}

cmd_init() {
  write_env_file
  if db_exists; then
    echo "database ${DB_NAME} already exists - keeping its data"
  else
    docker exec -i postgres psql -U "${PGUSER}" -d postgres \
      -c "CREATE DATABASE \"${DB_NAME}\"" >/dev/null
    echo "created database ${DB_NAME}"
  fi
  ( cd backend && .venv/bin/alembic upgrade head 2>&1 | tail -2 )
  ( cd backend && PYTHONPATH=src:. .venv/bin/python ../tools/wms-ops/seed_standard.py \
      >/dev/null && echo "standard master data (units, location types) ready" )
  ( cd backend && PYTHONPATH=src:. .venv/bin/python ../tools/wms-ops/bootstrap_admin.py )
  echo
  echo "accounts: ${FFWMS_BOOTSTRAP_ADMIN:-admin} / ${FFWMS_BOOTSTRAP_APPROVER:-approver}"
  echo "password: ${FFWMS_BOOTSTRAP_PASSWORD}"
}

cmd_demo() {
  ( cd backend && PYTHONPATH=src:. .venv/bin/python ../tools/wms-ops/trial_seed.py "$@" )
}

cmd_build() {
  ( cd web && npm run build 2>&1 | tail -2 )
}

cmd_start() {
  if [[ -f "${PID_FILE}" ]] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
    echo "already running (pid $(cat "${PID_FILE}")) on http://${HOST}:${PORT}/app"
    return 0
  fi
  if curl -fsS "http://${HOST}:${PORT}/health" >/dev/null 2>&1; then
    echo "something already answers on http://${HOST}:${PORT} - not starting a second server"
    return 0
  fi
  if lsof -nP -iTCP:"${PORT}" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "port ${PORT} is already in use by another program:" >&2
    lsof -nP -iTCP:"${PORT}" -sTCP:LISTEN >&2
    echo "set FFWMS_TRIAL_PORT to a free port" >&2
    return 1
  fi
  [[ -f web/dist/index.html ]] || cmd_build
  # Detached on purpose: the server must outlive this shell, so every standard stream is
  # redirected and the process is put in its own session - otherwise the caller's pipe stays
  # open and this command appears to hang.
  # `nohup` (not `setsid`, which macOS lacks) plus full fd redirection: the server must
  # outlive this shell without holding the caller's pipe open.
  ( cd backend && exec nohup .venv/bin/uvicorn factoryflow.main:app \
      --host "${HOST}" --port "${PORT}" < /dev/null >>"${LOG_FILE}" 2>&1 ) &
  echo $! > "${PID_FILE}"
  disown || true
  for _ in $(seq 1 60); do
    if curl -fsS "http://${HOST}:${PORT}/health" >/dev/null 2>&1; then
      echo "started on http://${HOST}:${PORT}/app (log: ${LOG_FILE#"${ROOT}/"})"
      return 0
    fi
    sleep 0.5
  done
  echo "server did not become healthy - see ${LOG_FILE}" >&2
  tail -20 "${LOG_FILE}" >&2 || true
  return 1
}

cmd_stop() {
  if [[ -f "${PID_FILE}" ]] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
    kill "$(cat "${PID_FILE}")" && echo "stopped"
    rm -f "${PID_FILE}"
  else
    echo "not running"
    rm -f "${PID_FILE}"
  fi
}

cmd_status() {
  local pid="" healthy="no"
  [[ -f "${PID_FILE}" ]] && pid="$(cat "${PID_FILE}")"
  if curl -fsS "http://${HOST}:${PORT}/health" >/dev/null 2>&1; then healthy="yes"; fi
  if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
    echo "running (pid ${pid}) on http://${HOST}:${PORT}/app  [health: ${healthy}]"
  elif [[ "${healthy}" == "yes" ]]; then
    echo "a server answers on http://${HOST}:${PORT}/app but the pidfile is stale - 'stop' cleans it"
  else
    echo "not running"
    [[ -n "${pid}" ]] && rm -f "${PID_FILE}"
  fi
  echo "database: ${DB_NAME} @ ${PGHOST}:${PGPORT}"
}

cmd_logs() { tail -n "${1:-40}" "${LOG_FILE}"; }

case "${1:-status}" in
  init) shift; cmd_init "$@" ;;
  demo) shift; cmd_demo "$@" ;;
  build) shift; cmd_build "$@" ;;
  start) shift; cmd_start "$@" ;;
  stop) shift; cmd_stop "$@" ;;
  status) shift; cmd_status "$@" ;;
  logs) shift; cmd_logs "$@" ;;
  *) echo "usage: $0 {init|demo|build|start|stop|status|logs}" >&2; exit 2 ;;
esac
