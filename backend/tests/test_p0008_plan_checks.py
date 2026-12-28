"""Business-key checks before a proposal and at the first confirmed step."""

from sqlalchemy import select
from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.models import Warehouse
from test_p00051_capability_http_matrix import call, operator, uniq
from test_p00065_rework import offer
from test_p00065_runtime import scene, station, ROOT, inbound
from test_p0008_copilot_access import ask_as


def create(code, name="装配仓"):
    return dict(action="create", entity="warehouse", code=code, name=name)


def test_existing_warehouse_is_not_proposed(ask_as, db, scene):
    c, ask = ask_as
    auth = operator(
        db, scene, permissions=["masterdata.write", "*.global", "copilot.use"]
    )
    data = create(scene["wh"].code)
    job, path, _ = ask(auth, "创建仓库" + data["code"], [("CAP_MD_012", data)])
    assert job["state"] == "failed" and not job["pending"]
    assert "已存在" in job["events"][-1]["message"]
    assert (
        c.post(
            path + "/confirm", headers=auth, json=dict(revision=job["revision"])
        ).status_code
        == 409
    )


def test_same_code_with_different_name_in_batch(station, scene, db):
    c, u, *_ = station
    auth = operator(db, scene, permissions=["masterdata.write", "*.global"])
    code = uniq("wh")
    r = offer(
        c,
        auth,
        [
            dict(key="CAP-MD-012", payload=create(code, name))
            for name in ("一仓", "二仓")
        ],
    )
    assert r.status_code == 422
    assert not db.scalar(select(Warehouse.id).where(Warehouse.code == code))


def test_later_duplicate_found_before_first_write(station, db, scene):
    c, u, _, _, act, read, _ = station
    a, b = inbound(scene), inbound(scene)
    items = [dict(key="CAP-IN-006", payload=x) for x in (a, b)]
    job = offer(c, u, items).json()
    key = ROOT + "/jobs/" + job["id"]
    assert call(c, u, "CAP-IN-006", b).status_code == 200
    assert act(key, "confirm").status_code == 200
    record = read(key)
    assert record["state"] == "failed" and not [
        e for e in record["events"] if e["kind"] == "tool"
    ]
    assert list(
        db.scalars(
            select(InboundOrder.order_no).where(
                InboundOrder.order_no.in_([a["order_no"], b["order_no"]])
            )
        )
    ) == [b["order_no"]]
    assert offer(c, u, items, "retry-new").status_code == 422


def test_other_owner_not_reported_as_existing(station, db, scene):
    c, u, *_ = station
    b = inbound(scene)
    assert call(c, u, "CAP-IN-006", b).status_code == 200
    other = operator(
        db, scene, permissions=["inbound.read", "inbound.write"], owner=scene["oy"].id
    )
    r = offer(
        c, other, [dict(key="CAP-IN-006", payload=dict(b, owner_id=scene["oy"].id))]
    )
    assert r.status_code == 200
    assert "已存在" not in r.text
