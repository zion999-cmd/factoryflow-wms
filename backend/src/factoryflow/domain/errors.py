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
