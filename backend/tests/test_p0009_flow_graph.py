"""Validate every branch before publishing or simulating a WMS flow."""

import pytest
from factoryflow.errors import ValidationError
from factoryflow.services import flow_graph as fg


def routing(topic="scrap"):
    graph = fg.template(topic)
    graph["nodes"][1]["seats"] = [{"role_id": 1}]
    return graph


def node(key, kind, **attrs):
    return dict(id=key, kind=kind, x=100, y=20, title=key, **attrs)


def edge(a, b, port="next"):
    return {"from": a, "to": b, "port": port}


def split():
    g = routing()
    g["nodes"] += [
        node(
            "amount",
            "decision",
            condition=dict(field="qty", op="ge", value="200", unit="kg"),
        ),
        node(
            "double",
            "approval",
            join="all",
            minutes=10,
            seats=[{"role_id": 2}, {"role_id": 3}],
        ),
    ]
    g["edges"] = [
        edge("start", "amount"),
        edge("amount", "double", "yes"),
        edge("amount", "sign", "no"),
        edge("double", "sign"),
        *g["edges"][1:],
    ]
    return g


def test_typed_branches_do_not_round_or_guess():
    flow = split()
    assert fg.route("scrap", flow, dict(qty="200.0000", unit="kg")) == [
        "start",
        "amount",
        "double",
        "sign",
        "execute",
        "wait",
        "end",
    ]
    assert fg.route("scrap", flow, dict(qty="199.999999999999", unit="kg")) == [
        "start",
        "amount",
        "sign",
        "execute",
        "wait",
        "end",
    ]
    for facts in (
        {},
        dict(unit="EA", qty="200"),
        dict(qty="NaN", unit="kg"),
        dict(qty=200, unit="kg"),
    ):
        with pytest.raises(ValidationError):
            fg.route("scrap", flow, facts)


@pytest.mark.parametrize("topic", ["access", "adjust", "opening", "scrap"])
def test_final_action_and_evidence_required(topic):
    g = fg.template(topic)
    fg.validate(topic, g, draft=True)
    with pytest.raises(ValidationError):
        fg.validate(topic, g)
    g = routing(topic)
    assert fg.route(topic, g, {}) == ["start", "sign", "execute", "wait", "end"]
    g["nodes"][2]["target"] = "CAP-IN-008"
    with pytest.raises(ValidationError):
        fg.validate(topic, g)
    g = routing(topic)
    g["nodes"].pop(3)
    g["edges"] = g["edges"][:2] + [edge("execute", "end")]
    with pytest.raises(ValidationError, match="消费"):
        fg.validate(topic, g)


def test_reject_bypass_cycle_unreachable_and_arbitrary_settings():
    mutations = [
        lambda g: g["edges"][2].update(to="execute"),
        lambda g: g["edges"][3].update(to="amount"),
        lambda g: g["edges"].pop(2),
        lambda g: g["nodes"].append(node("unused", "notify")),
        lambda g: g["nodes"][1].update(script="custom"),
        lambda g: g["nodes"][1].update(join="partial"),
        lambda g: g["nodes"][1].update(seats=[{"role_id": True}]),
        lambda g: g["nodes"][1].update(seats=[{"role_id": 1}, {"role_id": 1}]),
        lambda g: g["nodes"][-2]["condition"].update(field="expression"),
        lambda g: g["nodes"][-2]["condition"].pop("unit"),
        lambda g: g["nodes"][-2]["condition"].update(value=1.0),
    ]
    for mutate in mutations:
        graph = split()
        mutate(graph)
        with pytest.raises(ValidationError):
            fg.validate("scrap", graph)


def test_receipt_cannot_omit_real_quality_or_task_evidence():
    g = fg.template("receipt")
    for status, sequence in [
        ("AVAILABLE", ["quality", "put", "stored"]),
        ("QUARANTINE", ["quality", "inspect", "inspected", "put", "stored"]),
        ("BLOCKED", ["exception", "investigation"]),
    ]:
        assert fg.route("receipt", g, {"quality": status, "inspection": False}) == [
            "start",
            "frozen",
            *sequence,
            "end",
        ]
    with pytest.raises(ValidationError):
        fg.route("receipt", g, {})
    g["nodes"][2]["condition"]["value"] = False
    with pytest.raises(ValidationError):
        fg.validate("receipt", g)
    g = fg.template("receipt")
    g["nodes"][4]["target"] = "stored"
    with pytest.raises(ValidationError):
        fg.validate("receipt", g)
