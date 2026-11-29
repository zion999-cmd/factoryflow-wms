"""Bind-address guard for the mock.

The mock is a test harness, not a service. Its control plane (``/_mock/*``) can
reset state, inject faults and toggle auth — it has no authentication and must
never be exposed to a network. Therefore:

* the default bind address is loopback only;
* a non-loopback address requires an explicit opt-in
  (``RCSMOCK_ALLOW_REMOTE=true``) and produces a loud warning;
* nothing in this module makes the control plane production-safe.
"""

from __future__ import annotations

import ipaddress

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

REMOTE_WARNING = (
    "SECURITY: rcs-mock is now listening on a non-loopback address. "
    "Its /_mock control plane has NO authentication and can reset state, "
    "inject faults and toggle auth. This is a test harness only — it provides "
    "no production security guarantee."
)


class RemoteBindRefused(RuntimeError):
    """Raised when a non-loopback bind is requested without explicit opt-in."""


def is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    candidate = host.strip("[]")
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def resolve_bind_host(host: str, allow_remote: bool) -> str:
    """Return the host to bind, refusing remote binds without opt-in."""
    if is_loopback(host):
        return host
    if not allow_remote:
        raise RemoteBindRefused(
            f"refusing to bind rcs-mock to non-loopback address {host!r}. "
            "The mock is a test harness with an unauthenticated control plane. "
            "Set RCSMOCK_ALLOW_REMOTE=true to override explicitly."
        )
    return host
