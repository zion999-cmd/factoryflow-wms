#!/usr/bin/env bash
# 每次使用一个全新源库及恢复库。只接受本机测试专用容器和合成账套。
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
root=$PWD
instance=${1:?独立数据库容器完整 ID}
name=${2:?新账套后缀}
plant=${3:?process/discrete/distribution}
channel=${4:?internal/mcp}
[[ "$instance" =~ ^[a-f0-9]{64}$ && "$name" =~ ^[a-z0-9]{1,16}$ ]]
[[ "$channel" == internal || "$channel" == mcp ]]
[[ "$(docker inspect --format '{{.Id}}' "$instance")" == "$instance" ]]
[[ -x "${FFWMS_PLANT_PYTHON:?专用 CLI 环境的 Python 绝对路径}" && "$FFWMS_PLANT_PYTHON" == /* ]]
[[ "${FFWMS_TEST_DATABASE_URL:?}" == "${FFWMS_DATABASE_URL:?}" ]]
export FFWMS_PLANT_CHANNEL="$channel" PYTHONPATH="$root/backend/src:$root/backend/tests:$root/cli/src"
export PYTHONUNBUFFERED=1
unset FFWMS_AI_KEY FFWMS_AI_CONNECTIONS_FILE FFWMS_PLANT_SHIFT
src="factoryflow_test_v1_plant$name"
dst="${src}_restored"
endpoint=$(docker port "$instance" 5432/tcp)
backend/.venv/bin/python - "$src" "$endpoint" <<'PY'
import sys,os
from sqlalchemy.engine import make_url
uri=make_url(os.environ["FFWMS_DATABASE_URL"])
if (uri.database!=sys.argv[1] or uri.host!="127.0.0.1"
    or f"{uri.host}:{uri.port}"!=sys.argv[2] or uri.username!="factoryflow"
    or uri.query or not os.environ["FFWMS_DATABASE_URL"].endswith("/"+uri.database)):
    raise SystemExit("数据库身份不符")
PY
[[ "$(docker exec "$instance" psql -XAt -U factoryflow -d postgres -c "select count(*) from pg_database where datname in ('$src','$dst')")" == 0 ]]
case "$plant" in
 process) script=p0008_plant.py ;;
 discrete) script=p0008_discrete.py;export FFWMS_PLANT_SHIFT='制造工单已核清，交接前核对剩余物料' ;;
 distribution) script=p0008_distribution.py;export FFWMS_PLANT_SHIFT='综合仓退货及盘点后，交接前核对账面数量' ;;
 *) exit 2 ;;
esac
echo "新账套 $src 入口 $channel 类型 $plant"
(cd backend && .venv/bin/python -m pytest -v -s --tb=short "tests/$script")
bash tools/wms-ops/plant_restore.sh "$instance" "$src" "$dst"
export FFWMS_TEST_DATABASE_URL="${FFWMS_TEST_DATABASE_URL%/*}/$dst"
export FFWMS_DATABASE_URL="$FFWMS_TEST_DATABASE_URL"
cd backend
.venv/bin/python "tests/$script"
if [[ "$plant" == process ]]; then .venv/bin/python tests/p0008_process_extra.py; fi
.venv/bin/python tests/p0008_shift.py
echo "$dst 末班已核实"
