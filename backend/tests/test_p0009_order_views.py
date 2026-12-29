"""The database sorts filtered orders before pagination. Review reads cannot cross owners."""

import pytest
from test_p0007_document_review import scene, inbound, ok, http, operator, uniq, _stage
from test_p00051_capability_http_matrix import call


@pytest.mark.parametrize("receiving", [True, False])
def test_filtered_order_views(db, scene, receiving):
    c, h = http(db), operator(db, scene)
    wh = scene["wh"].id
    other = operator(db, scene, owner=scene["oy"].id)
    name = uniq("PO")
    ref = uniq("partner") + "%_"
    keys = {}
    stage = None if receiving else _stage(db, scene)
    for letter in "CAB":
        number = name + letter
        if receiving:
            payload = dict(inbound(scene), order_no=number, supplier_ref=ref)
            keys[number] = ok(c, h, "CAP-IN-006", payload)["inbound_order_id"]
        else:
            payload = dict(
                order_no=number,
                customer_ref=ref,
                warehouse_id=wh,
                owner_id=scene["ox"].id,
                staging_location_id=stage.id,
                lines=[dict(product_id=scene["product"].id, qty="3")],
            )
            keys[number] = ok(c, h, "CAP-OUT-001", payload)["order_id"]
    key = "CAP-WEB-001" if receiving else "CAP-WEB-002"

    def read(actor, **kw):
        item = ok(c, actor, key, dict(warehouse_id=wh, search=ref, limit=1, **kw))
        return item["orders"] if receiving else item

    for order, letters in [
        ("number", "ABC"),
        ("reverse_number", "CBA"),
        ("oldest", "CAB"),
        ("latest", "BAC"),
    ]:
        for pos, letter in enumerate(letters):
            page = read(h, order_sort=order, offset=pos)
            assert page["total"] == 3
            (row,) = page["rows"]
            assert row["order_no"] == name + letter and row["id"] == keys[name + letter]
    identity = {"inbound_order_id" if receiving else "order_id": keys[name + "A"]}
    assert read(h, **identity)["total"] == 1
    assert read(other, **identity)["total"] == 0
    invalid = call(c, h, key, dict(order_sort="other"))
    assert invalid.status_code == 400
    assert invalid.headers["x-error-code"] == "CONTRACT_VIOLATION"
