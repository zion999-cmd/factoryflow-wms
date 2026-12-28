#!/usr/bin/env bash
# Local test-only copy. Keep both source and dump. Never drop or overwrite a database.
set -euo pipefail
umask 077
C=${1:?container ID}
SOURCE=${2:?source database}
DEST=${3:?new target database}
[[ "$C" =~ ^[0-9a-f]{64}$ && "$SOURCE" != "$DEST" ]]
for name in "$SOURCE" "$DEST"; do
  [[ "$name" =~ ^factoryflow_test_v1_plant[a-z0-9_]{1,35}$ ]]
done
[[ "$(docker inspect -f '{{.Id}}' "$C")" == "$C" ]]
[[ "$(docker port "$C" 5432/tcp)" =~ ^127\.0\.0\.1:[0-9]+$ ]]
T=$(mktemp -d "${TMPDIR:-/tmp}/ffwms-plant.XXXXXXXX")
printf '合成账套私有备份目录 %s\n' "$T"
function plant_snapshot8(){
 docker exec -i "$C" psql -X -v ON_ERROR_STOP=1 -qAt -U factoryflow -d "$1" <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT format('SELECT %L, count(*), md5(string_agg(to_jsonb(t)::text, chr(10) ORDER BY to_jsonb(t)::text)) FROM public.%I t',tablename,tablename) FROM pg_tables where schemaname='public' order by tablename
\gexec
COMMIT;
SQL
}
test "$(docker exec "$C" psql -U factoryflow -d "$SOURCE" -Atc 'select current_database()')" = "$SOURCE"
test "$(docker exec "$C" psql -U factoryflow -d "$SOURCE" -Atc 'select version_num from alembic_version')" = 0076
plant_snapshot8 "$SOURCE" > "$T/$DEST.before"
docker exec "$C" pg_dump --no-owner --no-acl -U factoryflow -d "$SOURCE" -Fc > "$T/$DEST.dump"
docker exec "$C" createdb -U factoryflow "$DEST"
docker exec -i "$C" pg_restore -U factoryflow --exit-on-error --single-transaction --no-owner --no-acl -d "$DEST" < "$T/$DEST.dump"
plant_snapshot8 "$DEST" > "$T/$DEST.after"
cmp "$T/$DEST.before" "$T/$DEST.after"
wc -l "$T/$DEST.after"
