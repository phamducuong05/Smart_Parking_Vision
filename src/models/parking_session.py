"""SQLAlchemy ORM model for `parking_sessions`."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db import Base

if TYPE_CHECKING:
    from src.models.parking_event import ParkingEvent


class ParkingSession(Base):
    """Tracks a single vehicle stay: unique code (XE-0001), arrival/departure, pause, and hold time."""

    __tablename__ = "parking_sessions"

    __table_args__ = (
        CheckConstraint("slot >= 1 AND slot <= 4", name="slot_range"),
        CheckConstraint(
            "status IN ('parked', 'paused', 'completed')",
            name="status_valid",
        ),
        CheckConstraint(
            "end_reason IS NULL OR end_reason IN ("
            "'normal_departure', 'system_shutdown', 'crash_recovery', "
            "'camera_lost_timeout', 'camera_lost_left')",
            name="end_reason_valid",
        ),
        CheckConstraint("paused_seconds >= 0", name="paused_seconds_non_negative"),
        CheckConstraint("duration_seconds >= 0", name="duration_seconds_non_negative"),
        Index("ix_parking_sessions_slot_status", "slot", "status"),
        Index("ix_parking_sessions_status", "status"),
        Index("ix_parking_sessions_arrived_at", "arrived_at"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    session_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    slot: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="parked")

    arrived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    end_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    events: Mapped[list[ParkingEvent]] = relationship(
        back_populates="session",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"ParkingSession(code={self.session_code!r}, slot={self.slot}, status={self.status!r})"
