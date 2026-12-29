"""原单伙伴、外部参考及分类版本分别核实。"""
from sqlalchemy import select

from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.services import partner_service
from test_p00051_capability_http_matrix import http, operator, scene, uniq  # noqa: F401
from test_p0007_document_review import (
    decision, submit_payload, configure, rule, approver, inbound, ok,
)
from test_p0007_putaway import after_wait
from test_p0008_receipt_access import accepted, account, post, refused, retain
from test_p0008_action_receipts import access

# pytest resolves shared fixtures via their imported names.
# ruff: noqa: F811


def make(db, scene, roles=("SUPPLIER", "CUSTOMER")):
    send = access(db, scene, {"masterdata.read", "masterdata.write", "config.manage", "*.global"})
    code = uniq("Steel")
    key = dict(group="partner.category", code=code)
    send("CFG-002", write=True, **key, action="create", name="原料厂")
    party = dict(name="钢材伙伴", code=uniq("supplier"), roles=list(roles),
                 linked_owner_ids=[scene["ox"].id], classification=dict(code=code, version=1))
    row = send("CFG-007", write=True, action="create", **party)["row"]
    return send, key, dict(id=row["id"], version=row["version"])


def test_pending_approval_preserves_issued_facts_and_roles(db, scene):
    c, h = http(db), operator(db, scene)
    other = operator(db, scene, owner=scene["oy"].id)
    reviewer, role = approver(db, scene)
    send, key, partner = make(db, scene)
    configure(c, h, rule(scene, [role]))
    lookup = dict(action="describe", **key)
    assert ok(c, other, "CAP-CFG-001", lookup)["partners"] == dict(total=0, rows=[])
    current = ok(c, h, "CAP-CFG-001", lookup)["partners"]
    assert current["total"] == 1 and current["rows"][0]["classification"]["version"] == 1
    body = dict(inbound(scene), partner=partner, supplier_ref="外部-0008")
    ref = uniq("in")
    result = accepted(c, h, "CAP-IN-006", body, ref)
    order = result["inbound_order_id"]
    review = ok(c, h, "CAP-DOC-002", submit_payload(c, h, order))
    pending = ok(c, reviewer, "CAP-DOC-001", {"view":"pending"})
    row, = pending["rows"]
    assert row["partner"]["classification"]["name"] == "原料厂"
    send("CFG-007", write=True, action="update", id=partner["id"], expected_version=1, name="新名称")
    send("CFG-007", write=True, action="disable", id=partner["id"], expected_version=2)
    send("CFG-002", write=True, action="disable", **key, expected_version=1)
    assert accepted(c, h, "CAP-IN-006", body, ref) == result
    query = dict(partner_id=partner["id"])
    assert ok(c, other, "CAP-WEB-001", query)["orders"]["total"] == 0
    item, = ok(c, h, "CAP-WEB-001", query)["orders"]["rows"]
    assert item["supplier_ref"] == "外部-0008" and item["partner"]["name"] == "钢材伙伴"
    assert item["partner"]["classification"]["version"] == 1
    assert ok(c, reviewer, "CAP-DOC-004", decision(review))["state"] == "approved"
    assert ok(c, h, "CAP-WEB-013", dict(inbound_order_id=order))["state"] == "open"
    rejected = dict(inbound(scene), partner=dict(partner, version=3))
    assert post(c, h, "CAP-IN-006", rejected, uniq("disabled")).status_code == 404
    assert not db.scalar(select(InboundOrder).filter_by(order_no=rejected["order_no"]))


def test_wrong_role_inactive_classification_and_changed_version(db, scene):
    send, key, partner = make(db, scene, ["SUPPLIER"])
    c, h = http(db), operator(db, scene)
    q = dict(order_no=uniq("OUT"), warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
             partner=partner, customer_ref="外部-002", lines=[dict(product_id=scene["product"].id, qty="1")])
    assert post(c, h, "CAP-OUT-001", q, uniq("role")).status_code == 404
    send("CFG-007", write=True, action="update", id=partner["id"], expected_version=1, roles=["CUSTOMER"])
    assert post(c, h, "CAP-OUT-001", q, uniq("stale")).status_code == 409
    send("CFG-002", write=True, action="disable", **key, expected_version=1)
    q["partner"] = dict(partner, version=2)
    assert post(c, h, "CAP-OUT-001", q, uniq("inactive")).status_code == 409
    assert not db.scalar(select(OutboundOrder).filter_by(order_no=q["order_no"]))
    send("CFG-007", write=True, action="update", id=partner["id"], expected_version=2, classification=None)
    q["partner"] = dict(partner, version=3)
    _, role, staff = account(db, scene, ["outbound.write", "masterdata.read"])
    ref = uniq("out")
    accepted(c, staff, "CAP-OUT-001", q, ref)
    item, = ok(c, h, "CAP-WEB-002", dict(partner_id=partner["id"]))["rows"]
    assert item["partner"]["role"] == "CUSTOMER" and item["customer_ref"] == "外部-002"
    assert item["partner"]["classification"] is None
    retain(db, role, ["outbound.write"])
    refused(c, staff, "CAP-OUT-001", q, ref)


def test_owner_link_is_mandatory_and_version_rechecked_after_wait(db, scene, engine):
    send, key, partner = make(db, scene)
    c, h = http(db), operator(db, scene)
    other = send("CFG-007", write=True, action="create", code=uniq("other"), name="另一货主",
                 roles=["SUPPLIER"], linked_owner_ids=[scene["oy"].id])["row"]
    query = dict(inbound(scene), partner={"id": other["id"], "version": 1})
    assert post(c, h, "CAP-IN-006", query, uniq("wrong")).status_code == 404
    query["partner"] = partner
    partner_service.lock_changes(db, None, set())
    partner_service.update_partner(db, partner_id=partner["id"], scope=None,
                                   expected_version=1, name="并发修改", actor="editor")
    after_wait(engine, db, lambda: post(c, h, "CAP-IN-006", query, uniq("wait")))
    assert not db.scalar(select(InboundOrder).filter_by(order_no=query["order_no"]))


def test_standalone_warehouse_services_resolve_partner_keys():
    """Designer setup, seed and workers can load the domain without the ASGI app."""
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable, "-c",
            """
from factoryflow.services import inbound_service, masterdata_service, task_service
from factoryflow.db import Base

for name in ("inbound_order", "outbound_order"):
    ref, = Base.metadata.tables[name].c.partner_id.foreign_keys
    assert ref.column is Base.metadata.tables["partner"].c.id
""",
        ],
        check=True,
        timeout=30,
    )
