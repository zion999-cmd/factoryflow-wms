"""Integration Adapter contract.

Adapters translate external protocols (ERP / MES / RCS / AGV) into domain
events or business documents. They MUST NOT write to the core business
database directly, and a RCS/AGV task completion does NOT by itself post
stock: posting happens only via the core posting service based on a business
document.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class Adapter(ABC):
    name: str

    @abstractmethod
    def inbound(self, message: Any) -> None:
        """Translate an external message into a domain event or document."""

    @abstractmethod
    def outbound(self, event: dict[str, Any]) -> None:
        """Translate a domain event into an external protocol call."""
