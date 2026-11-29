"""RC-01 .. RC-12 contract tests against the RCS-2000 V4.4 mock.

Each test names the acceptance item from P0002 §5. Provenance of every
asserted behaviour (vendor document / test-verified / ASSUMPTION) is recorded
in docs/research/rcs-v44-contract-mapping.md.
"""

from __future__ import annotations

import pytest

from conftest import PREFIX, headers, req_id, submit_body

TASK = f"{PREFIX}/api/robot/controller/task"


def _status(client, code: str) -> str:
    resp = client.post(f"{TASK}/query", json={"robotTaskCode": code}, headers=headers())
    assert resp.json()["code"] == "SUCCESS", resp.json()
    return resp.json()["data"]["taskStatus"]


def _callback(client, code: str, stage: str, method: str = "notifyPodArr") -> dict:
    """Post one 2.2.1 feedback and return the envelope data plus its code."""
    body = client.post(
        "/api/robot/reporter/task",
        json={
            "robotTaskCode": code,
            "singleRobotCode": "AMR-01",
            "extra": {
                "async": "0",
                "values": {
                    "mapCode": "RR",
                    "method": method,
                    "taskStage": stage,
                    "carrierCode": "99013",
                    "carrierType": "R7",
                    "slotCode": "BIN-01",
                    "slotCategory": "BIN",
                },
            },
        },
        headers=headers(),
    ).json()
    payload = dict(body.get("data") or {})
    payload["code"] = body.get("code")
    return payload


# --- RC-01: submit -> query -> simulated completion -------------------------
def test_rc01_submit_query_and_simulated_completion(client, submitted):
    code = submitted["robot_task_code"]

    queried = client.post(f"{TASK}/query", json={"robotTaskCode": code}, headers=headers()).json()
    assert queried["code"] == "SUCCESS"
    data = queried["data"]
    assert data["robotTaskCode"] == code
    assert data["taskType"] == "PF-LMR-COMMON"
    assert data["taskStatus"] == "QUEUE"
    assert [s["type"] for s in data["targetRoute"]] == ["STORAGE", "SITE"]

    assert _callback(client, code, "TASK_START")["accepted"] is True
    assert _status(client, code) == "EXECUTING"

    done = _callback(client, code, "TASK_COMPLETE", method="end")
    assert done["accepted"] is True
    assert done["taskStatus"] == "FINISHED"
    assert done["stockPosted"] is False

    final = client.post(f"{TASK}/query", json={"robotTaskCode": code}, headers=headers()).json()
    assert final["data"]["taskStatus"] == "FINISHED"


# --- RC-02: same request id replayed --------------------------------------
def test_rc02_same_request_id_is_not_recreated(client):
    rid = req_id()
    body = submit_body()
    first = client.post(f"{TASK}/submit", json=body, headers=headers(rid)).json()
    second = client.post(f"{TASK}/submit", json=body, headers=headers(rid)).json()

    assert first["code"] == "SUCCESS"
    assert second["code"] == "SUCCESS"
    assert second["data"]["robotTaskCode"] == first["data"]["robotTaskCode"]

    state = client.get("/_mock/state").json()
    assert len(state["tasks"]) == 1, "replay must not create a second robot task"


def test_rc02_same_request_id_different_body_is_duplicate(client):
    rid = req_id()
    client.post(
        f"{TASK}/submit",
        json=submit_body(targetRoute=[{"type": "SITE", "code": "S-A"}]),
        headers=headers(rid),
    )
    conflict = client.post(
        f"{TASK}/submit",
        json=submit_body(targetRoute=[{"type": "SITE", "code": "S-B"}]),
        headers=headers(rid),
    ).json()
    assert conflict["code"] == "Err_RequestDuplicate"


# --- RC-03: submit succeeded but the response was lost ---------------------
def test_rc03_lost_submit_response_recovers_by_query(client):
    rid = req_id()
    body = submit_body(robotTaskCode="RC03-TASK-1")

    lost = client.post(f"{TASK}/submit", json=body, headers=headers(rid)).json()
    assert lost["code"] == "SUCCESS"
    # Caller "never saw" the response and retries with a *new* request id but
    # the same business task code: the mock reports a duplicate instead of
    # silently creating a second robot task.
    retry = client.post(f"{TASK}/submit", json=body, headers=headers(req_id())).json()
    assert retry["code"] == "Err_RequestDuplicate"

    # Recovery path: query by the business-provided task code.
    found = client.post(
        f"{TASK}/query", json={"robotTaskCode": "RC03-TASK-1"}, headers=headers()
    ).json()
    assert found["code"] == "SUCCESS"
    assert found["data"]["robotTaskCode"] == "RC03-TASK-1"

    state = client.get("/_mock/state").json()
    assert len(state["tasks"]) == 1


# --- RC-04: duplicate and out-of-order callbacks --------------------------
def test_rc04_duplicate_complete_does_not_double_fire(client, submitted):
    code = submitted["robot_task_code"]
    _callback(client, code, "TASK_START")

    first = _callback(client, code, "TASK_COMPLETE", method="end")
    second = _callback(client, code, "TASK_COMPLETE", method="end")

    assert first["accepted"] is True and first["duplicate"] is False
    assert second["accepted"] is False and second["duplicate"] is True
    assert second["rejection"] == "duplicate_stage"
    assert second["taskStatus"] == "FINISHED"

    recs = client.get(f"/_mock/callbacks/{code}").json()
    assert recs["count"] == 3, "every callback is retained as evidence"


def test_rc04_out_of_order_callback_does_not_regress(client, submitted):
    code = submitted["robot_task_code"]
    _callback(client, code, "TASK_COMPLETE", method="end")
    assert _status(client, code) == "FINISHED"

    # A late TASK_START must not walk the status backwards.
    late = _callback(client, code, "TASK_START")
    assert late["taskStatus"] == "FINISHED"
    assert _status(client, code) == "FINISHED"


def test_rc04_repeatable_stage_is_accepted_again(client, submitted):
    code = submitted["robot_task_code"]
    first = _callback(client, code, "GET_CARRIER")
    second = _callback(client, code, "GET_CARRIER")
    assert first["accepted"] is True
    assert second["accepted"] is True
    assert second["duplicate"] is False

    stages = client.get(f"/_mock/callbacks/{code}").json()["acceptedStages"]
    assert stages.count("GET_CARRIER") == 2


def test_rc04_unknown_stage_is_rejected(client, submitted):
    code = submitted["robot_task_code"]
    resp = _callback(client, code, "NOT_A_STAGE")
    assert resp["accepted"] is False
    assert resp["rejection"] == "unknown_stage"


# --- RC-05: every documented task status maps -----------------------------
@pytest.mark.parametrize(
    "status", ["QUEUE", "WAIT", "EXECUTING", "FINISHED", "CANCELLED", "MANUALED"]
)
def test_rc05_all_documented_statuses_are_supported(client, submitted, status):
    code = submitted["robot_task_code"]
    client.post(f"/_mock/tasks/{code}/status", json={"status": status})
    assert _status(client, code) == status


def test_rc05_unknown_status_is_rejected_not_guessed(client, submitted):
    code = submitted["robot_task_code"]
    out = client.post(f"/_mock/tasks/{code}/status", json={"status": "TELEPORTED"}).json()
    assert "error" in out


# --- RC-06: cancel, repeat cancel, cancel/finish race ---------------------
def test_rc06_cancel_then_repeat_cancel_is_idempotent(client, submitted):
    code = submitted["robot_task_code"]
    url = f"{TASK}/cancel"

    first = client.post(url, json={"robotTaskCode": code}, headers=headers()).json()
    assert first["code"] == "SUCCESS"
    assert first["data"]["cancelled"] is True
    assert first["data"]["taskStatus"] == "CANCELLED"

    second = client.post(url, json={"robotTaskCode": code}, headers=headers()).json()
    assert second["code"] == "SUCCESS"
    assert second["data"]["taskStatus"] == "CANCELLED"


def test_rc06_cancel_unknown_task_reports_not_found(client):
    out = client.post(
        f"{TASK}/cancel", json={"robotTaskCode": "NOPE"}, headers=headers()
    ).json()
    assert out["code"] == "Err_TaskNotFound"


def test_rc06_cancel_after_finish_is_explicit_noop(client, submitted):
    code = submitted["robot_task_code"]
    _callback(client, code, "TASK_COMPLETE", method="end")
    out = client.post(f"{TASK}/cancel", json={"robotTaskCode": code}, headers=headers()).json()
    assert out["code"] == "SUCCESS"
    assert out["data"]["cancelled"] is False
    assert out["data"]["taskStatus"] == "FINISHED"


# --- RC-07: continue, illegal continue ------------------------------------
def test_rc07_continue_advances_sequence(client, submitted):
    code = submitted["robot_task_code"]
    out = client.post(
        f"{TASK}/extend/continue", json={"robotTaskCode": code, "sequence": 2}, headers=headers()
    ).json()
    assert out["code"] == "SUCCESS"
    assert out["data"]["currentSeq"] == 2
    assert out["data"]["taskStatus"] == "EXECUTING"


def test_rc07_repeat_continue_is_idempotent(client, submitted):
    code = submitted["robot_task_code"]
    url = f"{TASK}/extend/continue"
    client.post(url, json={"robotTaskCode": code, "sequence": 2}, headers=headers())
    again = client.post(url, json={"robotTaskCode": code, "sequence": 2}, headers=headers()).json()
    assert again["code"] == "SUCCESS"
    assert again["data"]["currentSeq"] == 2, "repeating must not double-advance"


def test_rc07_continue_after_terminal_is_rejected(client, submitted):
    code = submitted["robot_task_code"]
    _callback(client, code, "TASK_COMPLETE", method="end")
    out = client.post(
        f"{TASK}/extend/continue", json={"robotTaskCode": code, "sequence": 2}, headers=headers()
    ).json()
    assert out["code"] == "Err_DataValidationFailed"


def test_rc07_continue_with_unreachable_sequence_is_rejected(client, submitted):
    code = submitted["robot_task_code"]
    out = client.post(
        f"{TASK}/extend/continue", json={"robotTaskCode": code, "sequence": 9}, headers=headers()
    ).json()
    assert out["code"] == "Err_DataValidationFailed"


def test_rc07_continue_unknown_task(client):
    out = client.post(
        f"{TASK}/extend/continue", json={"robotTaskCode": "NOPE"}, headers=headers()
    ).json()
    assert out["code"] == "Err_TaskNotFound"


# --- RC-08: carrier bind / duplicate bind / unbind ------------------------
def test_rc08_bind_then_duplicate_bind_and_unbind(client):
    url_bind = f"{PREFIX}/api/robot/controller/carrier/bind"
    url_unbind = f"{PREFIX}/api/robot/controller/carrier/unbind"

    ok = client.post(url_bind, json={"carrierCode": "C1", "siteCode": "S1"}, headers=headers()).json()
    assert ok["code"] == "SUCCESS"

    same = client.post(url_bind, json={"carrierCode": "C1", "siteCode": "S1"}, headers=headers()).json()
    assert same["code"] == "SUCCESS", "re-binding to the same site is idempotent"

    conflict = client.post(
        url_bind, json={"carrierCode": "C1", "siteCode": "S2"}, headers=headers()
    ).json()
    assert conflict["code"] == "Err_Bound"

    unbound = client.post(url_unbind, json={"carrierCode": "C1"}, headers=headers()).json()
    assert unbound["code"] == "SUCCESS"
    assert unbound["data"]["carrierCode"] == "C1"

    again = client.post(url_unbind, json={"carrierCode": "C1"}, headers=headers()).json()
    assert again["code"] == "SUCCESS"
    assert again["data"]["alreadyUnbound"] is True


def test_rc08_bind_blocked_while_task_active(client, submitted):
    code = submitted["robot_task_code"]
    client.post(f"/_mock/tasks/{code}/status", json={"status": "EXECUTING"})
    out = client.post(
        f"{PREFIX}/api/robot/controller/carrier/bind",
        json={"carrierCode": "BIN-01", "siteCode": "S9"},
        headers=headers(),
    ).json()
    assert out["code"] == "Err_TaskFound"


def test_rc08_unbind_requires_an_identifier(client):
    out = client.post(
        f"{PREFIX}/api/robot/controller/carrier/unbind", json={}, headers=headers()
    ).json()
    assert out["code"] == "Err_DataValidationFailed"


# --- RC-09: resource request and decision --------------------------------
def test_rc09_resource_request_returns_a_decision(client, submitted):
    code = submitted["robot_task_code"]
    out = client.post(
        "/api/robot/reporter/resource",
        json={
            "robotTaskCode": code,
            "applyType": "APPLY_BIN",
            "resourceType": "ZONE",
            "resourceCode": "ZONE-A",
        },
        headers=headers(),
    ).json()
    assert out["code"] == "SUCCESS"
    assert out["data"]["type"] == "STORAGE"
    assert out["data"]["code"].startswith("MOCK-")


def test_rc09_resource_request_validation(client, submitted):
    code = submitted["robot_task_code"]
    missing = client.post(
        "/api/robot/reporter/resource",
        json={"robotTaskCode": code, "applyType": "APPLY_BIN"},
        headers=headers(),
    ).json()
    assert missing["code"] == "Err_DataValidationFailed"

    bad_type = client.post(
        "/api/robot/reporter/resource",
        json={
            "robotTaskCode": code,
            "applyType": "APPLY_EVERYTHING",
            "resourceType": "ZONE",
        },
        headers=headers(),
    ).json()
    assert bad_type["code"] == "Err_DataValidationFailed"


# --- RC-10: FINISHED must not post stock ---------------------------------
def test_rc10_finished_does_not_create_stock_ledger_entries(client, submitted):
    code = submitted["robot_task_code"]
    _callback(client, code, "TASK_START")
    done = _callback(client, code, "TASK_COMPLETE", method="end")

    assert done["stockPosted"] is False
    assert done["taskStatus"] == "FINISHED"

    state = client.get("/_mock/state").json()
    assert state["storesInventory"] is False
    # The mock has no inventory tables at all: only task/binding/callback state.
    assert set(state) == {
        "tasks",
        "bindings",
        "callbacks",
        "resourceCalls",
        "faults",
        "storesInventory",
    }


def test_rc10_mock_never_imports_the_stock_core():
    """The harness must be structurally incapable of writing stock."""
    import rcs_mock.app  # noqa: F401
    import sys

    assert not any(m.startswith("factoryflow") for m in sys.modules), (
        "rcs-mock must not import FactoryFlow's stock core"
    )


# --- RC-11: abnormal HTTP, error codes, timeouts -------------------------
def test_rc11_injected_error_code_keeps_diagnostics(client):
    client.post("/_mock/faults", json={"kind": "error_code", "code": "Err_Internal", "message": "boom"})
    out = client.post(f"{TASK}/query", json={"robotTaskCode": "ANY"}, headers=headers()).json()
    assert out["code"] == "Err_Internal"
    assert out["message"] == "boom"
    # Fault consumed: the next call behaves normally again.
    ok = client.post(
        f"{TASK}/submit", json=submit_body(), headers=headers()
    ).json()
    assert ok["code"] == "SUCCESS"


def test_rc11_injected_unreachable_is_recoverable(client):
    client.post("/_mock/faults", json={"kind": "unreachable"})
    with pytest.raises(Exception):
        client.post(f"{TASK}/submit", json=submit_body(), headers=headers())
    # Recovery: the mock answers normally afterwards.
    ok = client.post(f"{TASK}/submit", json=submit_body(), headers=headers()).json()
    assert ok["code"] == "SUCCESS"


def test_rc11_injected_inconsistency_is_detectable(client, submitted):
    code = submitted["robot_task_code"]
    _callback(client, code, "TASK_COMPLETE", method="end")

    client.post("/_mock/faults", json={"kind": "inconsistent"})
    inconsistent = client.post(
        f"{TASK}/query", json={"robotTaskCode": code}, headers=headers()
    ).json()
    assert inconsistent["data"]["taskStatus"] == "EXECUTING"
    assert inconsistent["data"]["extra"]["mockInconsistent"] is True

    # Reconciliation: a clean query agrees with the callback log.
    clean = client.post(f"{TASK}/query", json={"robotTaskCode": code}, headers=headers()).json()
    assert clean["data"]["taskStatus"] == "FINISHED"


def test_rc11_missing_request_id_is_rejected(client):
    out = client.post(f"{TASK}/submit", json=submit_body(), headers={}).json()
    assert out["code"] == "Err_DataValidationFailed"


def test_rc11_request_id_over_16_bytes_is_rejected(client):
    out = client.post(
        f"{TASK}/submit", json=submit_body(), headers=headers("a" * 17)
    ).json()
    assert out["code"] == "Err_DataValidationFailed"


def test_rc11_json_array_body_is_rejected(client):
    resp = client.post(
        f"{TASK}/submit", content=b"[1,2,3]", headers=headers()
    )
    assert resp.json()["code"] == "Err_DataValidationFailed"


def test_rc11_unsupported_task_type(client):
    out = client.post(
        f"{TASK}/submit", json=submit_body(taskType="PF-UNKNOWN"), headers=headers()
    ).json()
    assert out["code"] == "Err_TaskTypeNotSupport"


def test_rc11_bad_target_route(client):
    out = client.post(
        f"{TASK}/submit", json=submit_body(targetRoute=[]), headers=headers()
    ).json()
    assert out["code"] == "Err_TargetRouteError"


def test_rc11_query_unknown_task(client):
    out = client.post(f"{TASK}/query", json={"robotTaskCode": "NOPE"}, headers=headers()).json()
    assert out["code"] == "Err_TaskCodeNotFound"


# --- RC-12: trace / request id and signing ------------------------------
def test_rc12_request_and_trace_ids_are_echoed(client):
    rid = req_id()
    trace = "trace-abc-123"
    resp = client.post(
        f"{TASK}/submit", json=submit_body(), headers=headers(rid, **{"X-lr-trace-id": trace})
    )
    assert resp.headers["x-lr-request-id"] == rid
    assert resp.headers["x-lr-trace-id"] == trace
    assert resp.headers["content-type"].startswith("application/json")


def test_rc12_trace_id_over_limit_is_rejected(client):
    out = client.post(
        f"{TASK}/submit", json=submit_body(), headers=headers(**{"X-lr-trace-id": "t" * 33})
    ).json()
    assert out["code"] == "Err_DataValidationFailed"


def test_rc12_health_declares_auth_state_and_no_inventory(client):
    health = client.get("/_mock/health").json()
    assert health["status"] == "ok"
    assert health["storesInventory"] is False
    # Auth is OFF by default and must be visible, never assumed secure.
    assert health["authEnabled"] is False


def test_rc12_no_secret_material_in_responses(client, submitted):
    code = submitted["robot_task_code"]
    blob = client.get("/_mock/state").text
    for needle in ("mock-appsecret", "appSecret", "password"):
        assert needle not in blob
    assert code in blob
