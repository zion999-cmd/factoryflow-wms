"""Business Plugin contract.

Plugins observe business events and drive use-cases, but MUST NOT bypass the
core posting service to modify stock balances directly. The PluginContext only
exposes read-only queries and use-case entry points.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class PluginContext(Protocol):
    """Read-only view + use-case entry points exposed to plugins."""

    def stock_on_hand(self, location_id: int, product_id: int, batch: str | None = None) -> Any:
        """Read-only stock query."""
        ...


@runtime_checkable
class Plugin(Protocol):
    """Minimal plugin contract."""

    name: str

    def handle(self, event: str, payload: dict[str, Any], context: PluginContext) -> None:
        """Handle a business event. Must not write stock balances directly."""
        ...
