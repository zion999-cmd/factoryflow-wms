"""Run the mock: ``python -m rcs_mock``.

The bind address is guarded: non-loopback requires explicit opt-in because the
``/_mock`` control plane is unauthenticated and test-only.
"""

import sys

import uvicorn

from rcs_mock.bind import REMOTE_WARNING, RemoteBindRefused, is_loopback, resolve_bind_host
from rcs_mock.config import settings


def main() -> int:
    try:
        host = resolve_bind_host(settings.host, settings.allow_remote)
    except RemoteBindRefused as exc:
        print(f"rcs-mock: {exc}", file=sys.stderr)
        return 2

    if not is_loopback(host):
        print(REMOTE_WARNING, file=sys.stderr)

    uvicorn.run(
        "rcs_mock.app:app",
        host=host,
        port=settings.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
