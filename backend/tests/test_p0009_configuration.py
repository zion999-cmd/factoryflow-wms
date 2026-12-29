"""Enterprise definitions, real server sessions, no synthetic lock timing."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from test_p00051_capability_http_matrix import scene
from factoryflow.errors import ConflictError
from factoryflow.services import definition_service as definitions


def test_concurrent_retirement_cannot_overwrite_a_new_revision(db, engine):
    key = dict(group="reason", code="Q" + uuid4().hex)
    definitions.create_item(db, **key, name="到货异常", actor="setup")
    db.commit()

    def retire():
        with Session(engine) as other:
            try:
                definitions.set_active(other, **key, expected_version=1, active=False, actor="retire")
                other.commit()
                return "retired"
            except ConflictError:
                other.rollback()
                return "stale"

    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            definitions.update_item(db, **key, expected_version=1, name="到货晚点", actor="edit")
            holder = db.scalar(text("select pg_backend_pid()"))
            second = pool.submit(retire)
            deadline = monotonic() + 15
            with engine.connect() as observer:
                while not observer.scalar(text("""
                    select exists(select 1 from pg_stat_activity where datname=current_database()
                        and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))
                """), dict(holder=holder)):
                    observer.rollback()
                    assert monotonic() < deadline
            db.commit()
        finally:
            db.rollback()
        assert second.result(timeout=20) == "stale"
    current = definitions.describe(db, **key)
    assert current["active"] and current["name"] == "到货晚点" and current["version"] == 2


def test_template_previews_and_replay(db, scene):
    from test_p0008_action_receipts import access

    send = access(db, scene, ["masterdata.read", "masterdata.write", "config.manage", "*.global"])
    for name, codes in [
        ("process-plant", ["RAW", "FEED"]),
        ("discrete-plant", ["PICK", "LINE_SIDE"]),
        ("mixed-warehouse", ["RETURNS", "PACK"]),
    ]:
        args = dict(warehouse_id=scene["wh"].id, template_code=name, area_codes=codes)
        proposal = send("CFG-005", action="preview", **args)
        assert {item["code"] for item in proposal["objects"]} == set(codes)
        assert not proposal["conflicts"]
        result = send("CFG-006", write=True, expected_digest=proposal["digest"], **args)
        assert {item["code"] for item in result["created"]} == set(codes)
        assert {r["action"] for r in send("CFG-005", action="preview", **args)["objects"]} == {"exists"}


def test_definition_history_scoped_references_and_rollback(db, scene):
    from factoryflow.domain.models import Product
    from test_p0008_action_receipts import access
    from test_p00051_capability_http_matrix import operator, http, call

    send = access(db, scene, ["masterdata.read", "config.manage", "*.global"])
    key = dict(group="product.category", code="C" + uuid4().hex)
    send("CFG-002", write=True, action="create", **key, name="合金")
    data = send("CFG-002", write=True, action="update", **key, name="铝合金", expected_version=1)
    assert data["item"]["version"] == 2
    scene["product"].category = key["code"]
    db.add(Product(category=key["code"], name="其他货主", sku=key["code"], owner_id=scene["oy"].id))
    db.commit()
    limited = operator(db, scene, permissions={"masterdata.read"})
    client = http(db)
    request = dict(**key, action="describe", limit=1, offset=0)
    details = call(client, limited, "CAP-CFG-001", request).json()["result"]
    assert details["products"] == dict(total=1, rows=[dict(sku=scene["product"].sku, name="Widget")])
    assert details["history"]["total"] == 2
    assert details["history"]["rows"][0]["name"] == "铝合金"
    assert send("CFG-001", **request)["products"]["total"] == 2
    assert call(client, limited, "CAP-CFG-001", dict(request, offset=1)).json()[
        "result"]["history"]["rows"][0]["name"] == "合金"
    definitions.set_active(db, **key, active=False, actor="rollback", expected_version=2)
    db.rollback()
    assert send("CFG-001", **request)["history"]["total"] == 2
    send("CFG-002", write=True, action="disable", **key, expected_version=2)
    current = send("CFG-001", **request)
    assert current["history"]["total"] == 3 and current["products"]["total"] == 2
    assert not current["item"]["active"] and current["history"]["rows"][0]["operation"] == "disable"
