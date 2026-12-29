"""Business definitions: the vocabulary a console offers, and the small part of it a customer
may extend (P0007 foundation design §3).

Two kinds of definition live in this product and they must not be confused:

* **Fixed vocabulary** — zone kinds, location kinds, mixing/access modes, quality states,
  carrier types with behaviour. The program decides the meaning: a customer may not add a value
  or redefine what an existing value does, because the validation, capacity and posting rules
  switch on those codes. They are published from the domain constants so the console and the
  services can never disagree.
* **Configurable categories** — product categories and business reason codes. They carry no
  behaviour, so a customer maintains them: stable code, editable name/description/sort order,
  enable/disable, never a physical delete once referenced.

The tables below store only what a customer may change. Fixed entries are *rendered* from code
into the same shape, with `editable=False`, so a single read contract serves both and no second
copy of the vocabulary can drift.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base


class DefinitionGroup(Base):
    """A namespace of codes. Groups themselves are registered by the program, not by users."""

    __tablename__ = "definition_group"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    #: `fixed` (program-owned) or `configurable` (customer-maintained).
    kind: Mapped[str] = mapped_column(String(16), default="configurable")
    description: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DefinitionItem(Base):
    """A customer-maintained code inside a configurable group."""

    __tablename__ = "definition_item"
    __table_args__ = (
        UniqueConstraint("group_code", "code", name="uq_definition_item_group_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_code: Mapped[str] = mapped_column(String(64), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(400), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Incremented on every change; a write must present the version it saw.
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DefinitionRevision(Base):
    """A committed definition value. Baseline means observed, not published at recorded_at."""

    __tablename__ = "definition_revision"

    item_id: Mapped[int] = mapped_column(primary_key=True)
    group_code: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(primary_key=True)
    operation: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(400))
    sort_order: Mapped[int]
    active: Mapped[bool]
    actor: Mapped[str | None] = mapped_column(String(128))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
