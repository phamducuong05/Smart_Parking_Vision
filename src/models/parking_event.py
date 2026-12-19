"""SQLAlchemy ORM model for `parking_events` (arrivals, departures, alerts, shutdowns)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db import Base

if TYPE_CHECKING:
    from src.models.parking_session import ParkingSession


class ParkingEvent(Base):
    """Audit log of vehicle arrivals, departures, alerts, and camera/system lifecycle events."""

    __tablename__ = "parking_events"

    __table_args__ = (
        Index("ix_parking_events_occurred_at", "occurred_at"),
        Index("ix_parking_events_event_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    session_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"),
        ForeignKey("parking_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    slot: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    session: Mapped[ParkingSession | None] = relationship(back_populates="events")

    def __repr__(self) -> str:
        return f"ParkingEvent(type={self.event_type!r}, slot={self.slot}, at={self.occurred_at!r})"
