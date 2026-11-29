"""Fault injection.

Every injectable fault is a *protocol-level* simulator: it must be possible to
show the failure, keep the diagnostic evidence, and recover.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from rcs_mock.store import MockState


@dataclass
class Fault:
    """One injectable fault.

    kind:
      * ``error_code``   – answer the next N calls with a vendor error code
      * ``timeout``      – sleep before answering (simulates a slow RCS)
      * ``unreachable``  – abort the connection (simulates network failure)
      * ``inconsistent`` – return a state that disagrees with the callback log
    """

    kind: str
    count: int = 1
    code: str | None = None
    message: str | None = None
    seconds: float = 0.0
    match: str | None = None  # optional endpoint path substring


class FaultInjector:
    def __init__(self, state: MockState) -> None:
        self.state = state

    def add(self, fault: Fault) -> None:
        queue = self.state.faults.setdefault(fault.kind, [])
        queue.append(fault)

    def clear(self) -> None:
        self.state.faults.clear()

    def take(self, kind: str, path: str) -> Fault | None:
        queue = self.state.faults.get(kind)
        if not queue:
            return None
        for index, fault in enumerate(queue):
            if fault.match and fault.match not in path:
                continue
            fault.count -= 1
            if fault.count <= 0:
                queue.pop(index)
                if not queue:
                    self.state.faults.pop(kind, None)
            return fault
        return None

    def apply(self, path: str) -> None:
        """Apply pre-response faults (raise or sleep)."""
        timeout = self.take("timeout", path)
        if timeout is not None and timeout.seconds:
            time.sleep(timeout.seconds)

        unreachable = self.take("unreachable", path)
        if unreachable is not None:
            raise ConnectionAbortedError(
                "injected network failure (simulated RCS unreachable)"
            )

    def error_for(self, path: str) -> tuple[str, str] | None:
        fault = self.take("error_code", path)
        if fault is None:
            return None
        return (fault.code or "Err_Internal", fault.message or "injected error")

    def is_inconsistent(self, path: str) -> bool:
        return self.take("inconsistent", path) is not None


def describe(state: MockState) -> dict[str, Any]:
    return {
        kind: [
            {
                "kind": f.kind,
                "remaining": f.count,
                "code": f.code,
                "seconds": f.seconds,
                "match": f.match,
            }
            for f in faults
        ]
        for kind, faults in state.faults.items()
    }
