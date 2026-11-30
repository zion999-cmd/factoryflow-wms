"""Core domain errors.

Semantics are unchanged from P0003.1; the classes now derive from the unified
error taxonomy so they carry stable codes, HTTP mappings and retryability.
"""

from __future__ import annotations

from decimal import Decimal

from factoryflow.errors import ConflictError, DomainError, ValidationError


class InsufficientStock(DomainError):
    """Raised when a posting would take a stock balance below zero."""

    code = "STOCK_INSUFFICIENT"
    http_status = 409
    retryable = False
    default_message = "insufficient stock"

    def __init__(
        self,
        location_id: int,
        product_id: int,
        batch: str | None,
        on_hand: Decimal,
        wanted: Decimal,
    ):
        self.location_id = location_id
        self.product_id = product_id
        self.batch = batch
        self.on_hand = on_hand
        self.wanted = wanted
        super().__init__(
            f"location {location_id} product {product_id} batch {batch!r} has "
            f"{on_hand} on hand, cannot remove {wanted}",
            details={
                "location_id": location_id,
                "product_id": product_id,
                "batch": batch,
                "on_hand": str(on_hand),
                "wanted": str(wanted),
            },
        )


class IdempotencyConflict(ConflictError):
    """Same command reference with different request content."""

    code = "IDEMPOTENCY_CONFLICT"
    http_status = 409
    retryable = False
    default_message = "idempotency key reused with different content"

    def __init__(self, command_ref: str, reason: str | None = None):
        self.command_ref = command_ref
        self.reason = reason
        super().__init__(
            f"command {command_ref!r} was already processed with different content"
            + (f": {reason}" if reason else ""),
            details={"command_ref": command_ref, "reason": reason} if reason
            else {"command_ref": command_ref},
        )


class PostingConflict(ConflictError):
    """Retryable database conflict (deadlock or serialization failure).

    The caller may retry with the same command_ref; idempotency makes the
    retry safe.
    """

    code = "POSTING_CONFLICT"
    http_status = 409
    retryable = True
    default_message = "posting conflicted; retry with the same command_ref"


class UomMismatch(ValidationError):
    """A posting line's unit of measure does not match the product's UOM."""

    code = "STOCK_UOM_MISMATCH"
    http_status = 422
    retryable = False
    default_message = "unit of measure mismatch"

    def __init__(self, product_id: int, expected: str, got: str):
        self.product_id = product_id
        self.expected = expected
        self.got = got
        super().__init__(
            f"product {product_id} expects uom {expected!r}, got {got!r}",
            details={"product_id": product_id, "expected": expected, "got": got},
        )


__all__ = [
    "IdempotencyConflict",
    "InsufficientStock",
    "PostingConflict",
    "UomMismatch",
]
