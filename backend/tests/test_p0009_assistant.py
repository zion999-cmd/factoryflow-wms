"""Assistant and agent use the human's private report space, with explicit approval."""

from sqlalchemy import select
from factoryflow.domain.reporting import ReportRevision
from factoryflow.identity import revoke_delegation
from test_p00065_runtime import station, scene, ROOT
from test_p00065_rework import offer
from test_p00051_third_review import _delegated_agent
from test_p00051_capability_http_matrix import call
from test_p0009_report_library import new
from test_p0009_partners import make

KEY = "CAP-RPT-025"


def test_private_edition(station, db, scene):
    c, h, seq, ask, act, read, _ = station
    save = new(scene)
    seq.extend([("CAP_RPT_025", save), "已保存"])
    key = ask("保存个人报表方案")
    assert read(key)["state"] == "waiting_confirmation"
    edition = select(ReportRevision).filter_by(title=save["title"])
    assert not db.scalar(edition)
    assert act(key, "confirm").status_code == 200
    assert read(key)["state"] == "succeeded"
    assert db.scalar(edition).author == read("/v1/auth/me")["principal_id"]
    for i, patch in enumerate(
        (dict(shared=True), dict(archived=True), dict(version=1))
    ):
        assert (
            offer(
                c, h, [dict(key=KEY, payload={**save, **patch})], ref="denied" + str(i)
            ).status_code
            == 422
        )


def test_agent_private_save(station, db, scene):
    c, h, _, _, _, read, _ = station
    parent = read("/v1/auth/me")["principal_id"]
    agent, a = _delegated_agent(
        db, scene, user_code=parent, permissions={"stock.read", "report.design"}
    )
    save = new(scene)
    assert call(c, a, KEY, save).status_code == 404
    response = offer(c, a, [dict(key=KEY, payload=save)])
    assert response.status_code == 200, response.text
    job = response.json()
    path = ROOT + "/jobs/" + job["id"]
    assert job["state"] == "waiting_confirmation"
    assert (
        c.post(
            path + "/confirm", headers=a, json=dict(revision=job["revision"])
        ).status_code
        == 403
    )
    (item,) = read(ROOT + "/reviews")
    decision = c.post(
        ROOT + "/reviews/" + job["id"],
        headers=h,
        json=dict(accept=True, revision=item["revision"], digest=item["digest"]),
    )
    assert decision.status_code == 200
    row = select(ReportRevision).filter_by(title=save["title"])
    assert not db.scalar(row)
    assert (
        c.post(
            path + "/resume", headers=a, json=dict(revision=decision.json()["revision"])
        ).status_code
        == 200
    )
    outcome = c.get(path, headers=a).json()
    assert outcome["state"] == "succeeded", outcome
    (edition,) = db.scalars(row)
    assert edition.author == parent and not edition.shared
    revoke_delegation(db, agent_code=agent, delegator_code=parent)
    db.commit()
    assert c.get(path, headers=a).status_code == 401


def test_dynamic_scope_filters_saved_conversation(station, db, scene):
    c, h, seq, ask, act, read, thread = station
    send, _, party = make(db, scene)
    payload = dict(
        warehouse_id=scene["wh"].id,
        owner_id=scene["ox"].id,
        action="partners",
        side="supplier",
    )
    seq.extend([("CAP_RPT_026", payload), "查询完成"])
    goal = "对账伙伴查询"
    path = ask(goal)
    result = read(path)
    assert result["state"] == "succeeded", result
    (event,) = [e for e in result["events"] if e["kind"] == "tool"]
    url = path + "/receipts/" + event["ref"]
    assert read(url)["result"]["data"]["rows"][0]["id"] == party["id"]
    send("CFG-007", write=True, action="disable", id=party["id"], expected_version=1)
    for u in (url, path):
        assert c.get(u, headers=h).status_code == 403
    assert not read(thread)["jobs"]
    assert (
        c.post(
            thread + "/jobs", headers=h, json=dict(goal=goal, client_ref="init")
        ).status_code
        == 403
    )
