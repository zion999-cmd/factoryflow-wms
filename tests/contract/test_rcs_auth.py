"""RC-12 supplement: Authorization header handling.

The vendor document fixes the ``Authorization`` shape and names HMAC-SHA256,
but does not pin down the canonical string closely enough to implement signing
safely. These tests therefore verify *what is documented* (header shape,
required identifiers) and assert that signature verification is explicitly
unavailable rather than silently accepted.
"""

from __future__ import annotations

import pytest

from conftest import PREFIX, headers, submit_body
from rcs_mock.auth import (
    SIGNED_HEADER_ORDER,
    AuthorizationError,
    SignatureVerificationUnavailable,
    parse_authorization,
    verify_signature,
)

TASK = f"{PREFIX}/api/robot/controller/task"

GOOD_AUTH = 'nonce="wab1tkh",method="HMAC-SHA256",timestamp="2021-01-01T00:00:00+08:00"'


def test_documented_authorization_shape_parses():
    auth = parse_authorization(GOOD_AUTH)
    assert auth.nonce == "wab1tkh"
    assert auth.method == "HMAC-SHA256"
    assert auth.timestamp.startswith("2021-01-01")


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "Bearer abc",
        'nonce="x"',
        'nonce="x",method="MD5",timestamp="t"',
        'method="HMAC-SHA256",nonce="x",timestamp="t"',
    ],
)
def test_malformed_authorization_is_rejected(value):
    with pytest.raises(AuthorizationError):
        parse_authorization(value)


def test_signed_header_order_matches_the_document():
    assert SIGNED_HEADER_ORDER == (
        "AUTHORIZATION",
        "HOST",
        "X-LR-APPKEY",
        "X-LR-REQUEST-ID",
        "X-LR-SOURCE",
        "X-LR-TRACE-ID",
        "X-LR-VERSION",
    )


def test_hmac_verification_is_not_guessed():
    """P0002 §3.4: do not invent a signing algorithm."""
    with pytest.raises(SignatureVerificationUnavailable):
        verify_signature(GOOD_AUTH, b"{}", "secret")


def test_auth_disabled_by_default_is_declared(client):
    health = client.get("/_mock/health").json()
    assert health["authEnabled"] is False


def test_auth_enabled_requires_the_header(client):
    client.post("/_mock/auth", json={"enabled": True})
    try:
        out = client.post(f"{TASK}/submit", json=submit_body(), headers=headers()).json()
        assert out["code"] == "Err_DataValidationFailed"
        assert "Authorization" in out["message"]

        ok = client.post(
            f"{TASK}/submit",
            json=submit_body(),
            headers=headers(**{"Authorization": GOOD_AUTH}),
        ).json()
        assert ok["code"] == "SUCCESS"
    finally:
        client.post("/_mock/auth", json={"enabled": False})


def test_disabling_auth_restores_open_behaviour(client):
    client.post("/_mock/auth", json={"enabled": True})
    client.post("/_mock/auth", json={"enabled": False})
    out = client.post(f"{TASK}/submit", json=submit_body(), headers=headers()).json()
    assert out["code"] == "SUCCESS"


def test_mock_never_echoes_the_app_secret(client):
    client.post("/_mock/auth", json={"enabled": True})
    try:
        out = client.post(
            f"{TASK}/submit",
            json=submit_body(),
            headers=headers(**{"Authorization": GOOD_AUTH}),
        )
        assert "mock-appsecret" not in out.text
    finally:
        client.post("/_mock/auth", json={"enabled": False})
