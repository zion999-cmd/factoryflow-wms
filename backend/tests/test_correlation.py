"""Correlation middleware / context tests (P0003.2 §三 / §8).

Covers: trusted vs untrusted inbound ids, concurrency isolation, no context
leak after a request, explicit business correlation propagation, and the rule
that trace/request/correlation/command_ref stay distinct identifiers.
"""

from __future__ import annotations

import io
import json
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from factoryflow.config import Environment, Settings
from factoryflow.observability import logging as obs_logging
from factoryflow.observability.context import (
    bind_business,
    current_context,
    is_trusted_id,
    sanitize_rejected_id,
)
from factoryflow.observability.logging import configure_logging, get_logger, reset_logging
from factoryflow.observability.middleware import install_observability

TRUSTED = "trace-0123456789abcdef"


def build_app(**trust) -> FastAPI:
    app = FastAPI()
    install_observability(app, **trust)

    @app.get("/ctx")
    def ctx() -> dict:
        c = current_context()
        return {
            "trace_id": c.trace_id,
            "request_id": c.request_id,
            "correlation_id": c.correlation_id,
            "command_ref": c.command_ref,
        }

    @app.get("/bind")
    def bind() -> dict:
        with bind_business(command_ref="cmd-42", warehouse_id="7") as bound:
            return {"command_ref": bound.command_ref, "warehouse_id": bound.warehouse_id}

    @app.get("/leak")
    def leak() -> dict:
        # After /bind finished, nothing should remain bound.
        c = current_context()
        return {"command_ref": c.command_ref, "warehouse_id": c.warehouse_id}

    @app.get("/log")
    def log_endpoint() -> dict:
        get_logger("test").info("from_endpoint", "hello")
        return {"ok": True}

    return app


@pytest.fixture()
def client():
    with TestClient(build_app()) as c:
        yield c


# --- id trust rules -------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    ["trace-0123456789abcdef", "abc12345", "A" * 64, "x-1.2_3:4"],
)
def test_trusted_ids_accepted(value):
    assert is_trusted_id(value) is True


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "short",
        "A" * 65,
        "bad id with spaces",
        "bad;id",
        "<script>",
        "id\ninjection",
    ],
)
def test_untrusted_ids_rejected(value):
    assert is_trusted_id(value) is False


def test_rejected_id_echo_is_sanitised_and_capped():
    echo = sanitize_rejected_id("bad\x00id\n" + "x" * 200)
    assert echo is not None
    assert len(echo) <= 64
    assert "\n" not in echo and "\x00" not in echo


# --- propagation ----------------------------------------------------------
def test_trusted_inbound_trace_id_is_reused(client):
    resp = client.get("/ctx", headers={"X-Trace-ID": TRUSTED})
    assert resp.json()["trace_id"] == TRUSTED
    assert resp.headers["x-trace-id"] == TRUSTED


def test_missing_trace_id_is_generated_and_returned(client):
    resp = client.get("/ctx")
    trace = resp.json()["trace_id"]
    assert trace and len(trace) == 32
    assert resp.headers["x-trace-id"] == trace


def test_untrusted_trace_id_is_replaced(client):
    resp = client.get("/ctx", headers={"X-Trace-ID": "bad id; DROP"})
    returned = resp.json()["trace_id"]
    assert returned != "bad id; DROP"
    assert is_trusted_id(returned)
    assert resp.headers["x-trace-id"] == returned


def test_inbound_request_id_is_separate_from_trace_id(client):
    resp = client.get(
        "/ctx", headers={"X-Trace-ID": TRUSTED, "X-Request-ID": "req-0123456789"}
    )
    body = resp.json()
    assert body["trace_id"] == TRUSTED
    assert body["request_id"] == "req-0123456789"
    assert body["trace_id"] != body["request_id"]
    assert resp.headers["x-request-id"] == "req-0123456789"


def test_correlation_id_is_none_unless_provided(client):
    assert client.get("/ctx").json()["correlation_id"] is None
    assert "x-correlation-id" not in client.get("/ctx").headers


def test_inbound_correlation_id_from_untrusted_source_is_replaced(client):
    """R03: a valid-looking but unverifiable correlation id is not trusted."""
    provided = client.get("/ctx", headers={"X-Correlation-ID": "corr-flow-0001"})
    minted = provided.json()["correlation_id"]
    assert minted != "corr-flow-0001", "a client must not be able to forge correlation"
    assert is_trusted_id(minted)
    assert provided.headers["x-correlation-id"] == minted


def test_untrusted_source_minting_is_logged_with_evidence():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app()) as local:
            local.get("/ctx", headers={"X-Correlation-ID": "corr-forged-0001"})
    finally:
        reset_logging()

    records = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    rejected = [r for r in records if r["event"] == "correlation_id_rejected"]
    assert rejected, records
    assert rejected[0]["details"]["rejected_correlation_id"] == "corr-forged-0001"


def test_trusted_source_correlation_id_is_propagated():
    app = build_app(trusted_correlation_sources={"testclient"})
    with TestClient(app) as local:
        resp = local.get("/ctx", headers={"X-Correlation-ID": "corr-flow-0001"})
    assert resp.json()["correlation_id"] == "corr-flow-0001"
    assert resp.headers["x-correlation-id"] == "corr-flow-0001"


def test_trusted_source_still_rejects_malformed_correlation_id():
    app = build_app(trusted_correlation_sources={"testclient"})
    with TestClient(app) as local:
        resp = local.get("/ctx", headers={"X-Correlation-ID": "bad id; DROP"})
    minted = resp.json()["correlation_id"]
    assert minted != "bad id; DROP"
    assert is_trusted_id(minted)


def test_trusted_source_token_grants_passthrough():
    app = build_app(
        trusted_correlation_header="x-ffwms-trusted-source",
        trusted_correlation_token="shared-secret-token",
    )
    with TestClient(app) as local:
        trusted = local.get(
            "/ctx",
            headers={
                "X-Correlation-ID": "corr-flow-0002",
                "X-FFWMS-Trusted-Source": "shared-secret-token",
            },
        )
        untrusted = local.get("/ctx", headers={"X-Correlation-ID": "corr-flow-0003"})
        wrong_token = local.get(
            "/ctx",
            headers={
                "X-Correlation-ID": "corr-flow-0004",
                "X-FFWMS-Trusted-Source": "not-the-token",
            },
        )
    assert trusted.json()["correlation_id"] == "corr-flow-0002"
    assert untrusted.json()["correlation_id"] != "corr-flow-0003"
    assert wrong_token.json()["correlation_id"] != "corr-flow-0004"


def test_trust_and_format_are_independent_checks():
    """A trusted source with a malformed id, and an untrusted source with a
    well-formed id, must both end up with a locally minted id."""
    app = build_app(trusted_correlation_sources={"testclient"})
    with TestClient(app) as local:
        malformed = local.get("/ctx", headers={"X-Correlation-ID": "<script>"})
    assert is_trusted_id(malformed.json()["correlation_id"])

    untrusted = build_app()
    with TestClient(untrusted) as local:
        wellformed = local.get("/ctx", headers={"X-Correlation-ID": "corr-0123456789"})
    assert wellformed.json()["correlation_id"] != "corr-0123456789"


def test_business_correlation_is_explicitly_propagated(client):
    out = client.get("/bind", headers={"X-Correlation-ID": "corr-flow-0002"}).json()
    assert out["command_ref"] == "cmd-42"
    assert out["warehouse_id"] == "7"


def test_command_ref_is_not_the_trace_id(client):
    out = client.get("/bind").json()
    # binding a business ref must not mutate trace/correlation identity
    ctx = client.get("/ctx").json()
    assert out["command_ref"] == "cmd-42"
    assert ctx["command_ref"] is None
    assert ctx["trace_id"] != "cmd-42"


def test_bind_business_rejects_unknown_fields():
    with pytest.raises(ValueError, match="unknown context fields"):
        with bind_business(trace_id="nope"):
            pass


# --- isolation & cleanup --------------------------------------------------
def test_context_is_cleared_after_request(client):
    client.get("/bind")
    assert current_context().command_ref is None
    assert current_context().trace_id is None


def test_concurrent_requests_do_not_mix_trace_ids():
    app = build_app()
    seen: dict[int, str] = {}
    errors: list[str] = []

    with TestClient(app) as client_local:
        def worker(index: int) -> None:
            try:
                resp = client_local.get("/ctx")
                seen[index] = resp.json()["trace_id"]
            except Exception as exc:  # pragma: no cover
                errors.append(str(exc))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert not errors
    assert len(seen) == 8
    assert len(set(seen.values())) == 8, "every request must get its own trace id"


def test_explicit_trace_ids_stay_isolated_across_threads():
    app = build_app()
    results: dict[str, str] = {}

    with TestClient(app) as client_local:
        def worker(name: str) -> None:
            resp = client_local.get("/ctx", headers={"X-Trace-ID": name})
            results[name] = resp.json()["trace_id"]

        names = [f"trace-thread-{i:04d}" for i in range(6)]
        threads = [threading.Thread(target=worker, args=(n,)) for n in names]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    for name in names:
        assert results[name] == name


# --- logging integration --------------------------------------------------
def test_endpoint_log_carries_request_trace_id():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app()) as client_local:
            client_local.get("/log", headers={"X-Trace-ID": TRUSTED})
    finally:
        reset_logging()

    records = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    endpoint = [r for r in records if r["event"] == "from_endpoint"]
    assert endpoint, records
    assert endpoint[0]["trace_id"] == TRUSTED


def test_untrusted_trace_id_is_logged_for_security_correlation():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app()) as client_local:
            client_local.get("/ctx", headers={"X-Trace-ID": "bad;id"})
    finally:
        reset_logging()

    records = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    rejected = [r for r in records if r["event"] == "trace_id_rejected"]
    assert rejected, records
    # Diagnostic echo lives in ``details`` so the record shape stays stable.
    assert rejected[0]["details"]["rejected_trace_id"] == "bad;id"


# --- P0003.2.2 item 4: trust boundaries at the edge / proxy / internal -----
def test_public_client_cannot_forge_a_trace_id_when_sources_are_configured():
    """Edge deployment: only the proxy may supply ids."""
    app = build_app(trusted_trace_sources={"proxy-only"})
    with TestClient(app) as local:
        resp = local.get("/ctx", headers={"X-Trace-ID": TRUSTED})
    # TestClient's peer is "testclient", not "proxy-only" → replaced.
    assert resp.json()["trace_id"] != TRUSTED
    assert is_trusted_id(resp.json()["trace_id"])


def test_trace_id_from_trusted_proxy_is_propagated():
    app = build_app(trusted_trace_sources={"testclient"})
    with TestClient(app) as local:
        resp = local.get("/ctx", headers={"X-Trace-ID": TRUSTED})
    assert resp.json()["trace_id"] == TRUSTED
    assert resp.headers["x-trace-id"] == TRUSTED


def test_trusted_proxy_still_rejects_malformed_trace_id():
    app = build_app(trusted_trace_sources={"testclient"})
    with TestClient(app) as local:
        resp = local.get("/ctx", headers={"X-Trace-ID": "bad id; DROP"})
    assert resp.json()["trace_id"] != "bad id; DROP"
    assert is_trusted_id(resp.json()["trace_id"])


def test_internal_service_can_propagate_both_ids_with_shared_token():
    app = build_app(
        trusted_trace_sources={"proxy-only"},
        trusted_correlation_sources=set(),
        trusted_correlation_header="x-ffwms-trusted-source",
        trusted_correlation_token="svc-token",
    )
    with TestClient(app) as local:
        resp = local.get(
            "/ctx",
            headers={
                "X-Trace-ID": TRUSTED,
                "X-Correlation-ID": "corr-internal-0001",
                "X-FFWMS-Trusted-Source": "svc-token",
            },
        )
    body = resp.json()
    assert body["trace_id"] == TRUSTED
    assert body["correlation_id"] == "corr-internal-0001"


def test_untrusted_trace_source_minting_is_logged():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app(trusted_trace_sources={"proxy-only"})) as local:
            local.get("/ctx", headers={"X-Trace-ID": TRUSTED})
    finally:
        reset_logging()

    records = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    rejected = [r for r in records if r["event"] == "trace_id_rejected"]
    assert rejected, records
    assert rejected[0]["details"]["rejected_trace_id"] == TRUSTED
