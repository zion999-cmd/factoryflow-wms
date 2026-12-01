from contextlib import contextmanager

"""Test-database safety guard.

Destructive operations (DROP SCHEMA / DROP DATABASE) must only ever run against
a dedicated, clearly-named test database. The name must come from controlled
configuration and pass identifier validation before it is used in any SQL.
"""

import re

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")
_ALLOWED_PREFIX = "factoryflow_test"


def assert_safe_test_database(name: str | None) -> str:
    """Validate a test database name before destructive operations.

    Raises RuntimeError unless the name is a safe SQL identifier that starts
    with the dedicated test prefix.
    """
    if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
        raise RuntimeError(f"unsafe test database name: {name!r}")
    if not name.startswith(_ALLOWED_PREFIX):
        raise RuntimeError(
            f"refusing destructive operation on non-test database: {name!r}"
        )
    return name


def verified_test_context(
    *,
    principal_id: str = "test-principal",
    permissions: set[str] | None = None,
    warehouse_ids: set[int] | None = None,
    owner_ids: set[int] | None = None,
):
    """A **test-only** verified context (RP-01 W2-F02 test factory).

    Deliberately absent from `factoryflow.security`'s exports so production code
    cannot pick it up by accident. It still goes through the real verifier, so it
    carries the same seal as a production context; what it bypasses is the
    credential exchange, not the validity check.
    """
    from factoryflow.security import StaticTokenVerifier

    spec = {
        "principal_id": principal_id,
        "principal_type": "service",
        "permissions": list(permissions or ()),
        "warehouse_ids": sorted(warehouse_ids or ()),
        "owner_ids": sorted(owner_ids or ()),
    }
    return StaticTokenVerifier({"test-token": spec}).verify("test-token")


def scoped_client(session, *, context):
    """`CapabilityClient` bound to an explicit verified context (tests only)."""
    from factoryflow.capabilities.client import CapabilityClient
    from factoryflow.capabilities.contracts import build_registry

    return CapabilityClient(session, context=context, registry=build_registry())


@contextmanager
def test_admission(*capability_ids: str):
    """Admit capabilities **for this test process only** (RP-01 W4-1A).

    The production allowlist is never modified: this sets a test-only override that
    `require_admission` consults in addition, and it refuses to run in production.
    A capability under review therefore stays unadmitted in the product while its
    controlled assembly can still be exercised.
    """
    from factoryflow.config import Environment, settings
    from factoryflow import security

    if settings.environment is Environment.PRODUCTION:
        raise RuntimeError("test admission is not available in production")
    previous = security._TEST_ADMISSION
    security._TEST_ADMISSION = frozenset(capability_ids)
    try:
        yield
    finally:
        security._TEST_ADMISSION = previous
