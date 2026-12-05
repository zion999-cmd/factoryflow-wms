"""Core domain: models, rules and the unified posting service."""

from factoryflow.domain.errors import (
    IdempotencyConflict,
    InsufficientStock,
    PostingConflict,
    UomMismatch,
)
from factoryflow.domain.masterdata import (
    LocationType,
    Lot,
    Owner,
    PackagingSpec,
    Serial,
    Site,
    StackPosition,
    StorageStack,
    Uom,
    UomConversion,
    Zone,
)
from factoryflow.domain.hu import Carrier, HandlingUnit, HuRelation, HuType
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.posting import (
    PostingLine,
    PostingResult,
    compute_payload_hash,
    move,
    post,
    rebuild_balances,
    rebuild_reserved,
)
from factoryflow.domain.reservation import (
    ReservationAllocation,
    ReservationCommand,
    ReservationGroup,
    ReservationRebuildRun,
    StockHold,
)

__all__ = [
    "Carrier",
    "HuType",
    "HandlingUnit",
    "HuRelation",
    "IdempotencyConflict",
    "InsufficientStock",
    "InventoryIdentity",
    "Location",
    "LocationType",
    "Lot",
    "Owner",
    "PackagingSpec",
    "PostingCommand",
    "PostingConflict",
    "PostingLine",
    "PostingResult",
    "Product",
    "ReservationAllocation",
    "ReservationCommand",
    "ReservationGroup",
    "ReservationRebuildRun",
    "Serial",
    "Site",
    "StackPosition",
    "StockBalance",
    "StockHold",
    "StockLedger",
    "StorageStack",
    "Uom",
    "UomConversion",
    "UomMismatch",
    "Warehouse",
    "Zone",
    "compute_payload_hash",
    "move",
    "post",
    "rebuild_balances",
    "rebuild_reserved",
]

# Package B/C/D domain modules register their tables here so that a standalone
# `from factoryflow.domain import X` cannot create a partially-mapped metadata
# (task_line references transfer_line and outbound_allocation).
from factoryflow.domain import inbound as inbound  # noqa: E402,F401
from factoryflow.domain import counting as counting  # noqa: E402,F401
from factoryflow.domain import outbound as outbound  # noqa: E402,F401
from factoryflow.domain import task as task  # noqa: E402,F401
from factoryflow.domain import transfer as transfer  # noqa: E402,F401

from factoryflow.domain import returns as returns  # noqa: E402,F401
