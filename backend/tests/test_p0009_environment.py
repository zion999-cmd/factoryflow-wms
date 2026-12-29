"""Verify reset exclusion on PostgreSQL without opening any other database."""

import pytest
from sqlalchemy import text

from factoryflow.testing import assert_safe_test_database, exclusive_test_database


@pytest.mark.parametrize(
    "name", ["factoryflow_testclone", "factoryflow_test_" + "a" * 50]
)
def test_reset_rejects_similar_and_truncated_names(name):
    with pytest.raises(RuntimeError):
        assert_safe_test_database(name)


def test_reset_competitor_cannot_remove_live_schema(engine):
    with engine.connect() as conn:
        original = conn.scalar(text("SELECT version_num FROM alembic_version"))
        with pytest.raises(RuntimeError, match="已有测试套件"):
            with exclusive_test_database(engine.url, reset=True):
                pytest.fail("并发重置意外获准")
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == original


def test_guard_rejects_other_deployment_before_reset(engine, monkeypatch):
    monkeypatch.setenv("FFWMS_LOCAL_INSTANCE", "other-instance")
    with pytest.raises(RuntimeError, match="本机测试实例"):
        with exclusive_test_database(engine.url, reset=True):
            pytest.fail("不同部署意外获准")
