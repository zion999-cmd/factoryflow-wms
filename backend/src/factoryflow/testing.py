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
    if not isinstance(name, str) or len(name) > 63 or not _IDENTIFIER.fullmatch(name):
        raise RuntimeError(f"unsafe test database name: {name!r}")
    if name != _ALLOWED_PREFIX and not name.startswith(_ALLOWED_PREFIX + "_"):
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


class TestAdmissionClient:
    """Capability client for an **unadmitted** capability, in tests only.

    Admission is overridden on this instance alone: nothing global is mutated, so two
    such clients can coexist with different admissions and a plain `CapabilityClient`
    in the same process keeps refusing both. Constructing one refuses when the
    environment looks like production, and it is never reachable from HTTP.
    """

    def __new__(cls, session, *, admitted, **kwargs):
        from factoryflow.config import Environment, settings
        from factoryflow.capabilities.client import CapabilityClient
        from factoryflow.security import CapabilityNotAdmitted

        if settings.environment is Environment.PRODUCTION:
            raise RuntimeError("test admission is not available in production")

        allowed = frozenset(admitted)

        class _Scoped(CapabilityClient):
            def check_admission(self, capability_id: str) -> None:
                if capability_id in allowed:
                    return
                raise CapabilityNotAdmitted(
                    f"{capability_id} is not admitted for this test client"
                )

        return _Scoped(session, **kwargs)


@contextmanager
def exclusive_test_database(url, *, reset):
    """Hold a dedicated connection across reset, migration and the whole suite."""
    import os

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.pool import NullPool

    parsed = make_url(url)
    name = assert_safe_test_database(parsed.database)
    engine = create_engine(parsed, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            db, user, owner, cluster = conn.execute(text("""
                SELECT current_database(), current_user, pg_get_userbyid(datdba),
                       current_setting('cluster_name')
                FROM pg_database WHERE datname=current_database()
            """)).one()
            expected = os.getenv("FFWMS_LOCAL_INSTANCE")
            if db != name or owner != user or (parsed.username and parsed.username != user):
                raise RuntimeError("测试连接与数据库身份不一致")
            if expected or user == "ff_test":
                if not expected or cluster != expected or user != "ff_test":
                    raise RuntimeError("请通过 ./wms 验证本机测试实例")
            if not conn.scalar(text("SELECT pg_try_advisory_lock(913725, 1)")):
                raise RuntimeError("TEST 已有测试套件运行，拒绝并行重置")
            if reset:
                if conn.scalar(text("""
                    SELECT EXISTS(SELECT FROM pg_stat_activity
                    WHERE datname=current_database() AND pid<>pg_backend_pid()
                    AND backend_type='client backend')
                """)):
                    raise RuntimeError("TEST 尚有业务连接，拒绝重置")
                conn.execute(text("DROP SCHEMA public CASCADE"))
                conn.execute(text("CREATE SCHEMA public"))
            conn.commit()
            yield
    finally:
        engine.dispose()
