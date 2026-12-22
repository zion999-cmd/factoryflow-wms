-- 仅用于独立 PostgreSQL 验收库。在无业务写入窗口分别执行，psql -XAt -v ON_ERROR_STOP=1。
BEGIN READ ONLY;
SELECT format('SELECT %L, count(*), md5(coalesce(string_agg(d, '''' ORDER BY d), '''')) FROM
 (SELECT md5(to_jsonb(t)::text) d FROM %I.%I t) AS rows',
 tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname='public'
AND tablename NOT IN ('alembic_version','integration_route','integration_release','integration_inbox','integration_outbox','integration_check') ORDER BY tablename
\gexec
COMMIT;
