"""Read-only, test-only acceptance oracle. No reference to assistant text or model answers."""

import os
import sys
from sqlalchemy import create_engine, text


def check(c, tag, channel):
    field = "F" + tag
    actor = ("A" if channel == "external" else "M") + tag
    names = dict(actor=actor, field=field, tag=tag, reviewer="M" + tag)

    def facts(sql):
        return c.execute(text(sql), names).all()

    def only(sql):
        (row,) = facts(sql)
        return tuple(row)

    assert only(
        "select count(*) from warehouse where code in ('W'||:tag,'V'||:tag)"
    ) == (2,)
    assert (
        only("""select count(*) from zone z join warehouse w on w.id=z.warehouse_id
        where w.code in ('W'||:tag,'V'||:tag) and z.code in ('ZA'||:tag,'ZB'||:tag)""")
        == (4,)
    )
    assert only("select count(*) from product where sku in ('P'||:tag,'R'||:tag)") == (
        2,
    )
    (names["prod"],) = only("select id from product where sku='P'||:tag")
    (names["wh"],) = only("select id from warehouse where code='W'||:tag")
    assert only(
        "select count(*) from inbound_order where warehouse_id=:wh and order_no='PO'||:tag"
    ) == (1,)
    assert only("""select o.state,s.state from outbound_order o join shipment s on s.outbound_order_id=o.id
        where o.order_no='SO'||:tag and o.warehouse_id=:wh""") == ("shipped", "shipped")
    assert facts(
        "select kind,state from warehouse_task where warehouse_id=:wh order by kind"
    ) == [("pick", "posted"), ("putaway", "posted")]
    assert only(
        "select assigned_to from warehouse_task where warehouse_id=:wh and kind='pick'"
    ) == (field,)
    assert only(
        "select sum(on_hand),sum(reserved),sum(held) from stock_balance where product_id=:prod"
    ) == (6, 0, 0)
    assert dict(
        facts("""select movement_type,sum(qty_change) from stock_ledger where product_id=:prod
        group by movement_type""")
    ) == dict(receipt=10, shipment=-4, putaway=0, pick=0, hu_load_in=4, hu_load_out=-4)
    assert only(
        "select count(*),sum(qty_change),bool_and(actor=:field) from stock_ledger where product_id=:prod"
    ) == (8, 6, True)
    assert only("""select status,requested_by,decided_by,consumed_by from approval_request
        where warehouse_id=:wh and requested_by=:actor""") == (
        "consumed",
        actor,
        "approver",
        actor,
    )
    assert (
        only("""select count(*),sum(jsonb_array_length(page->'plan')),count(*) filter(where attempts>0)
        from assistant_run where boundary->>'actor'=:actor and state='succeeded'""")
        == (7, 29, 0 if channel == "external" else 4)
    )
    assert (
        only("""select count(*),count(distinct cmd.command_ref),bool_and(
        cmd.status='succeeded' and cmd.principal_id=:actor and cmd.capability_id=e->>'key')
        from assistant_run r cross join lateral jsonb_array_elements(r.events) e
        join api_command cmd on cmd.command_ref=e->>'ref' where r.boundary->>'actor'=:actor and e->>'kind'='tool'""")
        == (29, 29, True)
    )
    assert only(
        """select count(*) from audit_event where actor_id=:actor and action='copilot.waiting_field'"""
    ) == (2,)
    if channel == "external":
        assert (
            only("""select count(*) from audit_event a join assistant_run r on a.entity_id=r.id
            where r.boundary->>'actor'=:actor and a.actor_id=:reviewer and a.action='copilot.review'""")
            == (6,)
        )
    print(
        tag,
        channel,
        "29 receipts; 8 ledger rows; 10 received - 4 shipped = 6; reserved=held=0; independent approval consumed",
    )


if __name__ == "__main__":
    db = create_engine(os.environ["FFWMS_DATABASE_URL"])
    assert (
        db.url.host == "127.0.0.1"
        and db.url.port == 55488
        and db.url.database == "factoryflow_pda_rework"
    )
    with db.connect() as conn:
        conn.execute(text("set transaction read only"))
        assert conn.scalar(text("select current_database()")) == db.url.database
        for arg in sys.argv[1:]:
            check(conn, *arg.split(":"))
