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
