"""Test-database safety guard tests (acceptance 8).

Destructive operations must refuse to run against any database that is not a
dedicated test database.
"""

import pytest

from factoryflow.testing import assert_safe_test_database


@pytest.mark.parametrize(
    "name",
    ["mydb", "postgres", "factoryflow_dev", "template0", "production", "wms_test"],
)
def test_non_test_databases_are_rejected(name):
    with pytest.raises(RuntimeError, match="non-test database|unsafe test database"):
        assert_safe_test_database(name)


@pytest.mark.parametrize(
    "name",
    [
        # SQL injection attempts and odd identifiers
        "factoryflow_test; DROP DATABASE mydb",
        "factoryflow_test--",
        'factoryflow_test"',
        "FactoryFlow_Test",
        "factoryflow test",
        "",
        None,
        123,
    ],
)
def test_unsafe_identifiers_are_rejected(name):
    with pytest.raises(RuntimeError):
        assert_safe_test_database(name)


def test_valid_test_database_is_accepted():
    assert assert_safe_test_database("factoryflow_test") == "factoryflow_test"
    assert (
        assert_safe_test_database("factoryflow_test_p00031")
        == "factoryflow_test_p00031"
    )


def test_conftest_refuses_unsafe_url(monkeypatch):
    """The conftest guard itself rejects a non-test database URL."""
    import tests.conftest as conftest

    monkeypatch.setattr(
        conftest,
        "TEST_DATABASE_URL",
        "postgresql+psycopg://user:pw@localhost:5433/mydb",
    )
    with pytest.raises(RuntimeError, match="non-test database"):
        conftest._test_database_name()
