"""Core domain errors."""

from decimal import Decimal


class InsufficientStock(Exception):
    """Raised when a posting would take a stock balance below zero."""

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
            f"{on_hand} on hand, cannot remove {wanted}"
        )


class IdempotencyConflict(Exception):
    """Same command reference with different request content."""

    def __init__(self, command_ref: str):
        self.command_ref = command_ref
        super().__init__(
            f"command {command_ref!r} was already processed with different content"
        )


class PostingConflict(Exception):
    """Retryable database conflict (deadlock or serialization failure).

    The caller may retry with the same command_ref; idempotency makes the
    retry safe.
    """


class UomMismatch(Exception):
    """A posting line's unit of measure does not match the product's UOM."""

    def __init__(self, product_id: int, expected: str, got: str):
        self.product_id = product_id
        self.expected = expected
        self.got = got
        super().__init__(
            f"product {product_id} expects uom {expected!r}, got {got!r}"
        )
