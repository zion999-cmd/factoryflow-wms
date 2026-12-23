"""发布记录、入站消息、事务反馈。外部版本与内部业务版本分别持久化。"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base


class Route(Base):
    __tablename__ = "integration_route"
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    peer_id: Mapped[int] = mapped_column(ForeignKey("app_principal.id"))
    kind: Mapped[str]
    version: Mapped[int]
    enabled: Mapped[bool]


class Release(Base):
    __tablename__ = "integration_release"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("integration_route.id"))
    version: Mapped[int]
    enabled: Mapped[bool]
    mapping: Mapped[dict] = mapped_column(JSONB)
    digest: Mapped[str]
    note: Mapped[str]
    actor: Mapped[str]
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Inbox(Base):
    __tablename__ = "integration_inbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("integration_route.id"))
    mapping_version: Mapped[int]
    message_id: Mapped[str]
    idem: Mapped[str]
    digest: Mapped[str]
    external_ref: Mapped[str]
    revision: Mapped[int]
    envelope: Mapped[dict] = mapped_column(JSONB)
    state: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    attempts: Mapped[int] = mapped_column(default=0)
    version: Mapped[int] = mapped_column(default=1)
    reason: Mapped[str | None]
    result: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Outbox(Base):
    __tablename__ = "integration_outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("integration_inbox.id"))
    version: Mapped[int]
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)
    comparison: Mapped[str | None]


class Check(Base):
    __tablename__ = "integration_check"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("integration_outbox.id"))
    state: Mapped[str]
    evidence: Mapped[dict] = mapped_column(JSONB)
    actor: Mapped[str]
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DemandLink(Base):
    """归属与授权确认版本。主报唯一性另由 0071 的部分唯一索引保证。"""
    __tablename__ = "integration_demand_link"
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    route_id: Mapped[int]
    mapping_version: Mapped[int]
    external_ref: Mapped[str]
    demand_id: Mapped[str]
    role: Mapped[str]
