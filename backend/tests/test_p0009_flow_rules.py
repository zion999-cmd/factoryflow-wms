"""流程草稿、影响预览、企业发布和接续，复用真实授权及命令回执。"""

# ruff: noqa: F401, F811
import pytest
from sqlalchemy import select
from factoryflow.identity import AppRole, AppPrincipal
from factoryflow.services.flow_graph import template
from test_p00051_capability_http_matrix import http, operator, scene, uniq, call
from test_p0008_receipt_access import post, accepted, account, retain, read

READ = "CAP-DOC-005"
APPLY = "CAP-DOC-006"
ADMIN = ["config.manage", "*.global"]
REVIEW = ["approval.read", "approval.decide"]


class Designer:
    def __init__(self, db, scene, topic):
        self.c = http(db)
        self.who, self.role, self.h = account(db, scene, ADMIN)
        self.topic = topic

    def query(self, action="flow_read", **more):
        response = call(
            self.c, self.h, READ, dict(action=action, topic=self.topic, **more)
        )
        assert response.status_code == 200, response.text[:250]
        return response.json()["result"]

    def apply(self, action, **more):
        return accepted(
            self.c,
            self.h,
            APPLY,
            dict(action=action, topic=self.topic, **more),
            uniq("flow"),
        )

    def save(self, drawing):
        return self.apply(
            "flow_save",
            version=self.query()["version"],
            graph=drawing,
            reason="保存业务方案",
        )

    def prepare(self, *, retire=False):
        basis = dict(version=self.query()["version"], reason="企业规则调整")
        result = self.query("flow_preview", retire=retire, **basis)
        return dict(**basis, digest=result["digest"])

    def publish(self, drawing):
        self.save(drawing)
        return self.apply("flow_publish", **self.prepare())

    def retire(self):
        return self.apply("flow_retire", **self.prepare(retire=True))


@pytest.fixture()
def designer(db, scene):
    registered = {}

    def create(topic):
        if topic not in registered:
            d = Designer(db, scene, topic)
            assert not d.query()["active"]
            registered[topic] = d
        return registered[topic]

    yield create
    db.rollback()
    for d in registered.values():
        if d.query()["active"]:
            d.retire()


def reviewer(db, scene, rights=REVIEW):
    name, role, h = account(db, scene, rights)
    seat = {
        "person_id": db.scalar(select(AppPrincipal.id).filter_by(code=name)),
        "role_id": db.scalar(select(AppRole.id).filter_by(code=role)),
    }
    return name, role, h, seat


def test_versioned_workflow_publication_and_retirement(db, scene, designer):
    d = designer("receipt")
    graph = template(d.topic)
    before = d.query()["version"]
    test = d.query(
        "flow_simulate", version=before, graph=graph, facts={"quality": "QUARANTINE"}
    )
    assert test["path"][3] == "inspect" and d.query()["version"] == before
    saved = d.save(graph)
    assert saved["state"] == "draft" and not d.query()["active"]
    plan = d.prepare()
    assert d.apply("flow_publish", **plan)["version"] == before + 2
    current = d.query()
    assert current["active"]["graph"] == graph
    assert (
        post(
            d.c,
            d.h,
            APPLY,
            dict(action="flow_publish", topic=d.topic, **plan),
            uniq("stale"),
        ).status_code
        == 409
    )
    graph["nodes"][0]["title"] = "新版本"
    d.save(graph)
    latest = d.query(limit=1)
    assert latest["more"] and latest["current"]["graph"] == graph
    assert latest["active"] == current["active"]
    changed = d.query("flow_preview", version=latest["version"], reason="更新")
    assert changed["changes"]["changed"] == ["新版本"]
    assert d.retire()["state"] == "retired"
    assert d.query()["active"] is None
    assert d.query(revision=before + 2)["current"] == current["active"]


def test_approval_role_membership_revalidated(db, scene, designer):
    d = designer("adjust")
    name, role, _, seat = reviewer(db, scene)
    options = d.query("flow_choices", source="role", selected_id=seat["role_id"])
    assert options["rows"][0]["code"] == role
    assert (
        d.query("flow_choices", source="person", role_id=seat["role_id"])["rows"][0][
            "code"
        ]
        == name
    )
    graph = template("adjust")
    graph["nodes"][1]["seats"] = [seat]
    saved = d.save(graph)
    spec = d.prepare()
    retain(db, role, ["approval.read"])
    assert (
        post(
            d.c,
            d.h,
            APPLY,
            dict(action="flow_publish", topic=d.topic, **spec),
            uniq("late"),
        ).status_code
        == 409
    )
    assert d.query()["version"] == saved["version"] and not d.query()["active"]


def test_draft_scope_and_legacy_receipt_protection(db, scene):
    c = http(db)
    _, role, h = account(db, scene, ADMIN)
    readback = dict(action="flow_read", topic="opening")
    detail = call(c, h, READ, readback).json()["result"]
    save = dict(
        action="flow_save",
        topic="opening",
        version=detail["version"],
        graph=template("opening"),
        reason="先存未配置的岗位",
    )
    ref = uniq("design")
    posted = accepted(c, h, APPLY, save, ref)
    invalid = dict(
        action="flow_preview",
        topic="opening",
        version=posted["version"],
        reason="尝试发布",
    )
    assert call(c, h, READ, invalid).status_code == 422
    retain(db, role, ["config.manage"])
    assert read(c, h, ref).status_code == 403
    assert post(c, h, APPLY, save, ref).status_code == 403
    assert call(c, h, READ, readback).status_code == 403
