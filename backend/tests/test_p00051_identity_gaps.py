"""P0005.1 rework §3 — self-service password, bootstrap admin, lockout under load."""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import select

from factoryflow.identity import AppPrincipal, bootstrap_admin, login
from factoryflow.testing import verified_test_context  # noqa: F401  (import sanity)

from test_p00051_capability_http_matrix import http, operator, scene, uniq  # noqa: F401

PASSWORD = "correct horse battery staple"


def test_self_service_password_change_requires_the_current_one(db, scene):
    client = http(db)
    headers = operator(db, scene)
    refused = client.post("/v1/auth/password", headers=headers,
                          json={"current_password": "wrong-password",
                                "new_password": "another-long-secret"})
    assert refused.status_code == 401, refused.text
    # The old credential still works after a refused change.
    assert client.get("/v1/capabilities", headers=headers).status_code == 200

    changed = client.post("/v1/auth/password", headers=headers,
                          json={"current_password": PASSWORD,
                                "new_password": "another-long-secret"})
    assert changed.status_code == 200, changed.text
    # The password change revoked the old session.
    assert client.get("/v1/capabilities", headers=headers).status_code == 401
    assert client.post("/v1/auth/login",
                       json={"code": "op-nonexistent", "password": PASSWORD}
                       ).status_code == 401


def test_bootstrap_admin_runs_once_and_never_with_a_default(db, scene):
    code = uniq("root")
    with pytest.raises(Exception):
        bootstrap_admin(db, code=code, password="short")   # too short
    db.rollback()

    admin = bootstrap_admin(db, code=code, password=PASSWORD)
    db.commit()
    assert admin.kind == "user"
    stored = db.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    assert stored.password_hash.startswith("$argon2id$")
    assert PASSWORD not in stored.password_hash

    # A second bootstrap is refused: the initial administrator exists exactly once.
    with pytest.raises(Exception):
        bootstrap_admin(db, code=uniq("root2"), password=PASSWORD)
    db.rollback()

    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    client = http(db)
    assert client.get("/v1/capabilities",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_lockout_counts_concurrent_failures(db, scene):
    client = http(db)
    headers = operator(db, scene)                # creates the principal
    from factoryflow.identity import AppPrincipal as _P

    code = db.scalar(select(_P.code).where(_P.kind == "user").order_by(_P.id.desc()))
    assert headers

    errors: list[int] = []
    lock = threading.Lock()

    def attempt() -> None:
        response = client.post("/v1/auth/login",
                               json={"code": code, "password": "definitely-wrong"})
        with lock:
            errors.append(response.status_code)

    threads = [threading.Thread(target=attempt) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors.count(401) == len(errors), errors
    # Five concurrent failures must leave the principal locked: even the right password
    # is refused now.
    assert client.post("/v1/auth/login",
                       json={"code": code, "password": PASSWORD}).status_code == 401
