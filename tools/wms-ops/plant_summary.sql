-- Synthetic acceptance only. No row details, payloads or credentials.
\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT current_database() ~ '^factoryflow_test_v1_plant[a-z0-9]+_restored$'
       AND (SELECT version_num FROM alembic_version)='0077' AS verified \gset
\if :verified
COPY (
  SELECT replace(replace(current_database(),'factoryflow_test_v1_plant',''),'_restored','') AS run,
         (SELECT count(*) FROM warehouse) AS warehouses,
         (SELECT count(*) FROM handling_unit) AS units,
         (SELECT count(*) FROM stock_balance WHERE on_hand>0) AS stocked,
         (SELECT count(*) FROM stock_balance WHERE reserved<>0) AS reserved,
         (SELECT count(*) FROM stock_balance WHERE held<>0) AS protected,
         (SELECT count(*) FROM stock_ledger) AS movements,
         (SELECT count(*) FROM warehouse_task) AS tasks,
         (SELECT count(*) FROM approval_request WHERE status='consumed') AS consumed,
         (SELECT count(*) FROM api_command) AS commands,
         (SELECT count(*) FROM audit_event) AS audits,
         (SELECT count(*) FROM stock_balance b FULL JOIN
            (SELECT location_id,identity_id,sum(qty_change) AS net
             FROM stock_ledger GROUP BY 1,2) l USING(location_id,identity_id)
          WHERE coalesce(on_hand,0)<>coalesce(net,0)) AS differences
) TO STDOUT WITH CSV HEADER;
\else
\echo '仅接受本次隔离恢复库'
SELECT 1/0;
\endif
COMMIT;
